import { RoundedBox } from '@react-three/drei';
import { ThreeCanvas } from '@remotion/three';
import React from 'react';
import { AbsoluteFill, interpolate, random, useCurrentFrame, useVideoConfig } from 'remotion';
import { clamp, easeIn, easeOut, lerp, pop, prog } from '../anim';
import { C, F } from '../theme';
import { roundRect, useCanvasTexture } from '../three/assets';
import { GL_PROPS, Glow, Phone, Studio, useRingTexture } from '../three/Devices';
import { Backdrop, Dust, Label, Words } from '../ui/primitives';

import T from '../timings.json';

const EV = T.scenes.zeroCert.events;
const SHATTER = EV.shatter;
const ICON_DROP = EV.iconDrop;
const W = 640;
const H = 420;

/** Generic browser certificate warning (not any specific browser's design). */
const Warning: React.FC = () => (
  <div style={{ width: W, height: H, borderRadius: 18, background: '#F4F6FB', padding: 44, boxSizing: 'border-box', fontFamily: F.text, color: '#202124', position: 'relative', overflow: 'hidden' }}>
    <svg width="64" height="64" viewBox="0 0 24 24">
      <path d="M12 2 1 21h22L12 2Z" fill="#D93025" />
      <rect x="11" y="9" width="2" height="6" rx="1" fill="#fff" />
      <circle cx="12" cy="17.6" r="1.2" fill="#fff" />
    </svg>
    <div style={{ fontSize: 38, fontWeight: 700, marginTop: 18, letterSpacing: '-0.01em' }}>Your connection is not private</div>
    <div style={{ fontSize: 22, color: '#5f6368', marginTop: 14, lineHeight: 1.4 }}>Attackers might be trying to steal your information from 192.168.1.42.</div>
    <div style={{ fontFamily: F.mono, fontSize: 18, color: '#5f6368', marginTop: 14 }}>NET::ERR_CERT_AUTHORITY_INVALID</div>
    <div style={{ position: 'absolute', left: 44, right: 44, bottom: 40, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
      <div style={{ fontSize: 22, color: '#5f6368', fontWeight: 600 }}>Advanced</div>
      <div style={{ fontSize: 22, color: '#fff', background: '#1A73E8', padding: '12px 26px', borderRadius: 8, fontWeight: 600 }}>Back to safety</div>
    </div>
  </div>
);

// Shards: jittered grid, each cell split into two triangles.
const COLS = 5;
const ROWS = 4;
const pt = (cx: number, cy: number) => {
  const edgeX = cx === 0 || cx === COLS;
  const edgeY = cy === 0 || cy === ROWS;
  const jx = edgeX ? 0 : (random(`sx${cx}-${cy}`) - 0.5) * 0.7;
  const jy = edgeY ? 0 : (random(`sy${cx}-${cy}`) - 0.5) * 0.7;
  return [((cx + jx) / COLS) * W, ((cy + jy) / ROWS) * H];
};
const SHARDS: Array<{ poly: number[][]; c: number[] }> = [];
for (let y = 0; y < ROWS; y++)
  for (let x = 0; x < COLS; x++) {
    const a = pt(x, y);
    const b = pt(x + 1, y);
    const c = pt(x + 1, y + 1);
    const d = pt(x, y + 1);
    const flip = random(`f${x}${y}`) > 0.5;
    const tris = flip ? [[a, b, c], [a, c, d]] : [[a, b, d], [b, c, d]];
    for (const t of tris) SHARDS.push({ poly: t, c: [(t[0][0] + t[1][0] + t[2][0]) / 3, (t[0][1] + t[1][1] + t[2][1]) / 3] });
  }

/** Phone home screen with an empty slot where the app icon lands. */
const useHomeTexture = (landed: boolean) =>
  useCanvasTexture(
    946,
    2048,
    92,
    (ctx, w, h) => {
      const g = ctx.createLinearGradient(0, 0, w, h);
      g.addColorStop(0, '#16233f');
      g.addColorStop(0.5, '#0d1017');
      g.addColorStop(1, '#2a1424');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      const blob = (x: number, y: number, r: number, col: string) => {
        const rg = ctx.createRadialGradient(x, y, 0, x, y, r);
        rg.addColorStop(0, col);
        rg.addColorStop(1, 'transparent');
        ctx.fillStyle = rg;
        ctx.fillRect(0, 0, w, h);
      };
      blob(200, 500, 600, 'rgba(59,139,255,0.35)');
      blob(800, 1600, 700, 'rgba(255,77,141,0.28)');
      ctx.fillStyle = '#F4F6FB';
      ctx.font = '600 52px Figtree, sans-serif';
      ctx.fillText('9:41', 90, 110);
      const cols = 4;
      const size = 168;
      const gapX = (w - 2 * 70 - cols * size) / (cols - 1);
      const tones = ['#2b3446', '#323c52', '#273041', '#394560', '#2e3a4f'];
      for (let r = 0; r < 5; r++)
        for (let c = 0; c < cols; c++) {
          const x = 70 + c * (size + gapX);
          const y = 260 + r * 290;
          if (r === 2 && c === 1) {
            if (landed) {
              ctx.fillStyle = '#F4F6FB';
              ctx.font = '600 34px Figtree, sans-serif';
              ctx.textAlign = 'center';
              ctx.fillText('OWC Pad', x + size / 2, y + size + 52);
              ctx.textAlign = 'left';
            }
            continue;
          }
          ctx.fillStyle = tones[(r * 3 + c) % tones.length];
          roundRect(ctx, x, y, size, size, 42);
          ctx.fill();
          ctx.fillStyle = 'rgba(255,255,255,0.08)';
          roundRect(ctx, x + 50, y + 50, size - 100, size - 100, 18);
          ctx.fill();
          ctx.fillStyle = 'rgba(201,209,224,0.55)';
          roundRect(ctx, x + 30, y + size + 26, size - 60, 16, 8);
          ctx.fill();
        }
      // dock
      ctx.fillStyle = 'rgba(255,255,255,0.10)';
      roundRect(ctx, 40, h - 300, w - 80, 230, 70);
      ctx.fill();
      for (let c = 0; c < 4; c++) {
        ctx.fillStyle = tones[(c + 2) % tones.length];
        roundRect(ctx, 70 + c * (size + gapX), h - 270, size, size, 42);
        ctx.fill();
      }
    },
    landed ? 1 : 0,
  );

// Slot (row 2, col 1) centre in screen-local units (portrait screen 0.924 x 2.0).
const SLOT_X = ((70 + 1 * (168 + (946 - 140 - 672) / 3) + 84) / 946 - 0.5) * 0.924;
const SLOT_Y = -((260 + 2 * 290 + 84) / 2048 - 0.5) * 2.0;

export const S4ZeroCert: React.FC = () => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const landed = frame >= ICON_DROP + 10;
  const home = useHomeTexture(landed);
  const ring = useRingTexture();

  // warning card
  const cardIn = pop(frame, 0, { damping: 16, stiffness: 120 });
  const strike = prog(frame, 22, 34, easeOut);
  const wobble = frame < SHATTER ? Math.sin(frame * 1.8) * Math.max(0, prog(frame, 30, SHATTER)) * 6 : 0;
  const t = Math.max(0, frame - SHATTER);

  // phone + icon
  const phoneIn = pop(frame, 50, { damping: 18, stiffness: 60 });
  const drop = pop(frame, ICON_DROP, { damping: 10, stiffness: 140 });
  const iconZ = lerp(1.6, 0.05, drop);
  const iconScale = lerp(2.2, 1, drop);
  const pulse = landed ? Math.max(0, 1 - (frame - ICON_DROP - 10) / 18) : 0;
  const out = prog(frame, 146, 158, easeIn);

  const url = 'https://192-168-1-42.local-ip.sh:5000';
  const typed = Math.floor(interpolate(frame, [EV.typeStart, EV.typeEnd], [0, url.length], clamp));

  return (
    <AbsoluteFill>
      <Backdrop glow={frame < SHATTER ? C.bad : C.p1} glowStrength={frame < SHATTER ? 0.18 : 0.3}>
        <Dust count={20} seed="z" opacity={0.25} />
      </Backdrop>

      {/* the warning, then the shatter */}
      {frame < SHATTER + 40 && (
        <AbsoluteFill style={{ perspective: 1400 }}>
          <div style={{ position: 'absolute', left: 1090, top: 310, width: W, height: H, transform: `rotateY(-14deg) rotateX(4deg) translateX(${wobble}px) scale(${0.7 + 0.3 * cardIn})`, opacity: Math.min(1, cardIn * 1.5) }}>
            {frame < SHATTER ? (
              <>
                <div style={{ boxShadow: '0 40px 100px rgba(0,0,0,0.6), 0 0 80px rgba(255,90,95,0.25)', borderRadius: 18 }}>
                  <Warning />
                </div>
                <svg width={W} height={H} style={{ position: 'absolute', left: 0, top: 0, overflow: 'visible' }}>
                  <line x1={-30} y1={H + 30} x2={-30 + (W + 60) * strike} y2={H + 30 - (H + 60) * strike} stroke={C.bad} strokeWidth={22} strokeLinecap="round" />
                </svg>
              </>
            ) : (
              SHARDS.map((s, i) => {
                const dx = s.c[0] - W / 2;
                const dy = s.c[1] - H / 2;
                const v = 9 + random(`v${i}`) * 9;
                const ang = Math.atan2(dy, dx) + (random(`a${i}`) - 0.5) * 0.6;
                const x = Math.cos(ang) * v * t * 1.6;
                const y = Math.sin(ang) * v * t * 1.1 + 0.9 * t * t;
                const rot = (random(`r${i}`) - 0.5) * 40 * t;
                const z = random(`z${i}`) * 30 * t;
                return (
                  <div
                    key={i}
                    style={{
                      position: 'absolute',
                      left: 0,
                      top: 0,
                      width: W,
                      height: H,
                      clipPath: `polygon(${s.poly.map(([px, py]) => `${px}px ${py}px`).join(',')})`,
                      transform: `translate3d(${x}px, ${y}px, ${z}px) rotateZ(${rot}deg) rotateX(${rot * 1.4}deg)`,
                      transformOrigin: `${s.c[0]}px ${s.c[1]}px`,
                      opacity: 1 - prog(frame, SHATTER + 14, SHATTER + 34),
                    }}
                  >
                    <Warning />
                  </div>
                );
              })
            )}
          </div>
          {frame >= SHATTER && frame < SHATTER + 8 && (
            <div style={{ position: 'absolute', left: 1410, top: 520, width: 900, height: 900, transform: 'translate(-50%,-50%)', borderRadius: '50%', background: 'radial-gradient(closest-side, rgba(255,255,255,0.55), transparent)', opacity: 1 - t / 8 }} />
          )}
        </AbsoluteFill>
      )}

      {/* phone home screen with the icon landing */}
      {frame >= 48 && (
        <AbsoluteFill style={{ opacity: 1 - out }}>
          <ThreeCanvas width={width} height={height} camera={{ fov: 30, position: [0, 0, 7.6] }} gl={GL_PROPS}>
            <Studio rimA={C.p1} rimB={C.p2} shadowY={-2.25} shadowX={2.1} shadowW={3.4} shadowOpacity={0.7 * phoneIn} />
            <group position={[lerp(2.4, 2.05, phoneIn), lerp(-5, -0.12, phoneIn) + Math.sin(frame / 20) * 0.03, 0]} rotation={[lerp(0.6, -0.05, phoneIn), lerp(-0.9, -0.3, phoneIn) + Math.sin(frame / 30) * 0.04, 0]} scale={1.66}>
              <Phone portrait screen={home} glow={C.p1} glowOpacity={0.45} />
              <group position={[SLOT_X, SLOT_Y, 0.043 + iconZ]} scale={iconScale * (1 + pulse * 0.12)}>
                {frame >= ICON_DROP - 2 && (
                  <>
                    <RoundedBox args={[0.165, 0.165, 0.02]} radius={0.04} smoothness={3}>
                      <meshPhysicalMaterial color={C.ink900} roughness={0.35} metalness={0.2} clearcoat={1} />
                    </RoundedBox>
                    <mesh position={[0, 0, 0.0115]}>
                      <planeGeometry args={[0.13, 0.13]} />
                      <meshBasicMaterial map={ring} transparent toneMapped={false} />
                    </mesh>
                    <Glow color={C.volt} size={0.6} opacity={0.25 + pulse * 0.8} position={[0, 0, -0.02]} />
                  </>
                )}
              </group>
            </group>
          </ThreeCanvas>
        </AbsoluteFill>
      )}

      {/* copy */}
      <AbsoluteFill style={{ justifyContent: 'center', paddingLeft: 130, flexDirection: 'column' }}>
        {frame < SHATTER + 4 ? (
          <div style={{ width: 820 }}>
            <div style={{ marginBottom: 26, opacity: prog(frame, 2, 10) }}>
              <Label>The old way</Label>
            </div>
            <Words text="Scary cert warnings?" start={4} size={88} exitAt={SHATTER - 4} />
          </div>
        ) : (
          <div style={{ width: 1060, opacity: 1 - prog(frame, 146, 156) }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 26, opacity: prog(frame, SHATTER + 4, SHATTER + 14) }}>
              <div style={{ width: 36, height: 4, borderRadius: 2, background: C.p1 }} />
              <Label>New · trusted HTTPS, automatically</Label>
            </div>
            <Words text="Install it like an app." start={SHATTER + 6} size={74} />
            <div style={{ height: 8 }} />
            <Words text="Zero certificates." start={SHATTER + 20} size={74} color={C.volt} />
            <div
              style={{
                marginTop: 40,
                display: 'inline-flex',
                alignItems: 'center',
                gap: 16,
                padding: '16px 26px',
                borderRadius: 999,
                background: C.ink800,
                border: `1.5px solid ${C.ink600}`,
                opacity: prog(frame, 96, 104),
                transform: `translateY(${(1 - prog(frame, 96, 106, easeOut)) * 16}px)`,
              }}
            >
              <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke={C.ok} strokeWidth="2.4" strokeLinecap="round">
                <rect x="4" y="10" width="16" height="11" rx="2.5" fill={`${C.ok}33`} />
                <path d="M8 10V7a4 4 0 0 1 8 0v3" />
              </svg>
              <div style={{ fontFamily: F.mono, fontSize: 28, fontWeight: 600, color: C.fog200, minWidth: 600 }}>
                {url.slice(0, typed)}
                <span style={{ opacity: frame % 16 < 8 ? 1 : 0, color: C.snow }}>▍</span>
              </div>
            </div>
            <div style={{ marginTop: 22, fontFamily: F.text, fontSize: 28, color: C.fog400, opacity: prog(frame, 112, 122) }}>
              Add to Home Screen just works · offline-ready PWA
            </div>
          </div>
        )}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
