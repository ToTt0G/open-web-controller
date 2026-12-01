import { ThreeCanvas } from '@remotion/three';
import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { clamp, easeIn, easeInOut, easeOut, lerp, pop, prog } from '../anim';
import { C, F } from '../theme';
import { GL_PROPS, Phone, Studio, useShotTexture } from '../three/Devices';
import { Backdrop, Dust, Label, Words } from '../ui/primitives';

/** Left text column used by every feature beat. */
export const FeatureText: React.FC<{ kicker: string; title: string; sub: string; start?: number; exitAt?: number; accent?: Record<number, string>; color?: string; width?: number }> = ({
  kicker,
  title,
  sub,
  start = 4,
  exitAt,
  accent,
  color,
  width = 820,
}) => {
  const frame = useCurrentFrame();
  const k = prog(frame, start, start + 10, easeOut);
  const s = prog(frame, start + 14, start + 26, easeOut);
  const out = exitAt !== undefined ? prog(frame, exitAt, exitAt + 8) : 0;
  return (
    <AbsoluteFill style={{ justifyContent: 'center', paddingLeft: 130, flexDirection: 'column' }}>
      <div style={{ width }}>
        <div style={{ opacity: k * (1 - out), transform: `translateX(${(1 - k) * -30}px)`, display: 'flex', alignItems: 'center', gap: 14, marginBottom: 26 }}>
          <div style={{ width: 36, height: 4, borderRadius: 2, background: color ?? C.p1 }} />
          <Label color={C.fog400} size={22}>
            {kicker}
          </Label>
        </div>
        <Words text={title} start={start + 3} size={80} weight={700} exitAt={exitAt} accent={accent} />
        <div
          style={{
            marginTop: 30,
            fontFamily: F.text,
            fontSize: 34,
            lineHeight: 1.35,
            color: C.fog200,
            opacity: s * (1 - out),
            transform: `translateY(${(1 - s) * 18}px)`,
            maxWidth: 700,
          }}
        >
          {sub}
        </div>
      </div>
    </AbsoluteFill>
  );
};

/** Beat: full layout. ~95 frames. */
export const S4Controls: React.FC = () => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const pad = useShotTexture('shots/controller-landscape.png', 2048, 946, 92);
  const inn = pop(frame, 0, { damping: 20, stiffness: 70 });
  const out = prog(frame, 84, 96, easeIn);
  const rotY = lerp(0.9, -0.32, inn) + interpolate(frame, [0, 96], [0, -0.18]) - out * 0.8;
  const rotX = lerp(-0.5, -0.12, inn) + Math.sin(frame / 18) * 0.03;
  return (
    <AbsoluteFill>
      <Backdrop glow={C.p1} glowStrength={0.3}>
        <Dust count={20} seed="c" opacity={0.25} />
      </Backdrop>
      <AbsoluteFill style={{ opacity: 1 - prog(frame, 88, 96) }}>
        <ThreeCanvas width={width} height={height} camera={{ fov: 30, position: [0, 0, 7.4] }} gl={GL_PROPS}>
          <Studio shadowY={-1.45} shadowX={1.6} shadowW={4.6} shadowOpacity={0.7} />
          <Phone screen={pad} glow={C.p1} glowOpacity={0.55} position={[lerp(4.5, 1.6, inn) + out * 3, -0.02, 0]} rotation={[rotX, rotY, 0.03]} scale={1.45} />
        </ThreeCanvas>
      </AbsoluteFill>
      <FeatureText kicker="Full Xbox layout" title={"Two sticks.\nFour shoulders."} sub="Triggers, bumpers, D-pad, L3 / R3 and ABXY, laid out for thumbs." exitAt={86} />
    </AbsoluteFill>
  );
};

/** Beat: rumble then gyro aim. ~110 frames. */
export const S4Feel: React.FC = () => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const pad = useShotTexture('shots/controller-landscape.png', 2048, 946, 92);
  const inn = pop(frame, 0, { damping: 20, stiffness: 80 });
  // rumble bursts
  const env = (a: number, b: number) => Math.max(0, Math.min(prog(frame, a, a + 2), 1 - prog(frame, b - 6, b)));
  const shake = Math.max(env(8, 22), env(28, 40) * 0.7);
  const jx = Math.sin(frame * 3.1) * 0.05 * shake;
  const jy = Math.cos(frame * 4.3) * 0.035 * shake;
  const jr = Math.sin(frame * 5.7) * 0.04 * shake;
  // gyro: smooth tilt sweep after frame 52
  const g = prog(frame, 50, 58);
  const tiltY = g * Math.sin(((frame - 52) / 46) * Math.PI * 1.2) * 0.42;
  const tiltX = g * Math.sin(((frame - 52) / 46) * Math.PI * 0.8) * 0.18;
  const out = prog(frame, 100, 112, easeIn);
  const px = lerp(4, 1.7, inn) + out * 3;
  const cx = 960 + (1.7 / (7.4 * Math.tan((15 * Math.PI) / 180))) * 540; // projected screen x of the phone centre
  const showGyro = frame >= 52;
  return (
    <AbsoluteFill>
      <Backdrop glow={showGyro ? C.p3 : C.p2} glowStrength={0.28 + shake * 0.2} />
      {/* haptic rings */}
      <AbsoluteFill style={{ pointerEvents: 'none' }}>
        {[0, 1, 2, 3, 4, 5].map((i) => {
          const t = (frame - 8 - i * 5) / 20;
          if (t < 0 || t > 1 || frame > 46) return null;
          return (
            <div
              key={i}
              style={{
                position: 'absolute',
                left: cx,
                top: 540,
                width: 900 * t + 300,
                height: (900 * t + 300) * 0.55,
                transform: 'translate(-50%,-50%)',
                borderRadius: '50%',
                border: `3px solid ${C.p2}`,
                opacity: (1 - t) * 0.55,
              }}
            />
          );
        })}
      </AbsoluteFill>
      <AbsoluteFill style={{ opacity: 1 - prog(frame, 104, 112) }}>
        <ThreeCanvas width={width} height={height} camera={{ fov: 30, position: [0, 0, 7.4] }} gl={GL_PROPS}>
          <Studio rimB={showGyro ? C.p3 : C.p2} shadowY={-1.45} shadowX={1.7} shadowW={4.4} shadowOpacity={0.65} />
          <Phone
            screen={pad}
            glow={showGyro ? C.p3 : C.p2}
            glowOpacity={0.55 + shake * 0.5}
            position={[px + jx, jy, 0]}
            rotation={[-0.08 + tiltX, -0.28 + tiltY, 0.02 + jr]}
            scale={1.45}
          />
        </ThreeCanvas>
      </AbsoluteFill>
      {/* gyro crosshair */}
      {showGyro && (
        <AbsoluteFill style={{ pointerEvents: 'none', opacity: prog(frame, 54, 62) * (1 - prog(frame, 98, 106)) }}>
          <div
            style={{
              position: 'absolute',
              left: cx + tiltY * 520,
              top: 250 - tiltX * 300,
              transform: 'translate(-50%,-50%)',
              width: 70,
              height: 70,
              borderRadius: '50%',
              border: `3px solid ${C.p3}`,
              boxShadow: `0 0 24px ${C.p3}88`,
            }}
          >
            <div style={{ position: 'absolute', left: '50%', top: -16, bottom: -16, width: 3, marginLeft: -1.5, background: C.p3 }} />
            <div style={{ position: 'absolute', top: '50%', left: -16, right: -16, height: 3, marginTop: -1.5, background: C.p3 }} />
          </div>
        </AbsoluteFill>
      )}
      {frame < 52 ? (
        <FeatureText kicker="Rumble" title="Feel every hit." sub="Game force feedback buzzes the phone in your hands." exitAt={44} color={C.p2} />
      ) : (
        <FeatureText kicker="Gyro aim" title="Tilt to aim." sub="Turn on gyro and your phone steers the right stick." start={52} exitAt={100} color={C.p3} />
      )}
    </AbsoluteFill>
  );
};

/** Beat: Windows + Linux. ~85 frames. */
export const S4Platforms: React.FC = () => {
  const frame = useCurrentFrame();
  const cards = [
    { os: 'Windows', drv: 'ViGEmBus', note: 'Xbox 360 pad', col: C.p1 },
    { os: 'Linux', drv: 'uinput', note: 'Xbox-style pad', col: C.p4 },
  ];
  const out = prog(frame, 76, 86);
  return (
    <AbsoluteFill>
      <Backdrop glow={C.p4} glowStrength={0.26}>
        <Dust count={18} seed="p" opacity={0.25} />
      </Backdrop>
      <AbsoluteFill style={{ perspective: 1600, opacity: 1 - out }}>
        <div style={{ position: 'absolute', left: 1010, top: 270, display: 'flex', gap: 40, alignItems: 'center' }}>
          {cards.map((c, i) => {
            const s = pop(frame, 6 + i * 8, { damping: 15, stiffness: 110 });
            const ry = lerp(i ? 80 : -80, i ? -10 : 10, s) + Math.sin((frame + i * 20) / 22) * 3;
            return (
              <div
                key={c.os}
                style={{
                  width: 360,
                  height: 520,
                  borderRadius: 22,
                  background: `linear-gradient(160deg, ${C.ink700}, ${C.ink800} 60%)`,
                  border: `1.5px solid ${C.ink600}`,
                  boxShadow: `0 40px 80px rgba(0,0,0,0.55), inset 0 1px 0 rgba(255,255,255,0.07), 0 0 90px ${c.col}33`,
                  transform: `rotateY(${ry}deg) translateY(${(1 - s) * 60}px) translateZ(${Math.sin((frame + i * 30) / 26) * 20}px)`,
                  opacity: Math.min(1, s * 1.4),
                  padding: 40,
                  display: 'flex',
                  flexDirection: 'column',
                  justifyContent: 'space-between',
                  overflow: 'hidden',
                  position: 'relative',
                }}
              >
                <div style={{ position: 'absolute', left: -80, right: -80, bottom: -160, height: 300, background: `radial-gradient(closest-side, ${c.col}55, transparent)` }} />
                <div style={{ width: 84, height: 84, borderRadius: 20, background: `${c.col}22`, border: `2px solid ${c.col}`, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <svg width="50" height="50" viewBox="0 0 24 24" fill="none" stroke={c.col} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M6 9h4M8 7v4M15 10h.01M18 8h.01M17.3 5H6.7a4 4 0 0 0-3.95 3.38L2 14.5A2.5 2.5 0 0 0 4.5 17c.8 0 1.5-.4 2-1l1.8-2h7.4l1.8 2c.5.6 1.2 1 2 1a2.5 2.5 0 0 0 2.5-2.5l-.75-6.12A4 4 0 0 0 17.3 5Z" />
                  </svg>
                </div>
                <div style={{ position: 'relative' }}>
                  <div style={{ fontFamily: F.display, fontWeight: 700, fontSize: 50, color: C.snow, letterSpacing: '-0.02em' }}>{c.os}</div>
                  <div style={{ fontFamily: F.mono, fontWeight: 600, fontSize: 30, color: c.col, marginTop: 10 }}>{c.drv}</div>
                  <div style={{ fontFamily: F.text, fontSize: 24, color: C.fog400, marginTop: 14 }}>Games see a real {c.note}</div>
                </div>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>
      <FeatureText kicker="Runs where you play" title={"Windows\n+ Linux."} sub="Plays nice with Steam, emulators and anything that takes an Xbox controller." exitAt={78} color={C.p4} width={760} />
    </AbsoluteFill>
  );
};

/** Beat: latency. ~85 frames. */
export const S5Latency: React.FC = () => {
  const frame = useCurrentFrame();
  const pts = new Array(48).fill(0).map((_, i) => {
    const v = 7 + 2.2 * Math.sin(i * 1.7 + frame / 6) * Math.sin(i * 0.37) + (i % 7 === 3 ? 2 : 0);
    return v;
  });
  const draw = prog(frame, 10, 50, easeOut);
  const ms = Math.round(pts[Math.floor(frame / 6) % pts.length]);
  const out = prog(frame, 76, 86);
  return (
    <AbsoluteFill>
      <Backdrop glow={C.ok} glowStrength={0.22} />
      {/* speed streaks */}
      <AbsoluteFill style={{ overflow: 'hidden', opacity: 1 - out }}>
        {new Array(26).fill(0).map((_, i) => {
          const y = 80 + ((i * 397) % 920);
          const len = 180 + ((i * 131) % 420);
          const speed = 60 + ((i * 53) % 70);
          const x = 2100 - (((frame * speed + i * 913) % 3000) as number);
          return (
            <div
              key={i}
              style={{
                position: 'absolute',
                left: x,
                top: y,
                width: len,
                height: 2 + (i % 3),
                borderRadius: 2,
                background: `linear-gradient(90deg, ${i % 4 === 0 ? C.p3 : C.fog400}aa, transparent)`,
                opacity: 0.18 + (i % 5) * 0.06,
              }}
            />
          );
        })}
      </AbsoluteFill>
      <AbsoluteFill style={{ opacity: 1 - out }}>
        <div style={{ position: 'absolute', left: 1040, top: 300, width: 720 }}>
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 18,
              padding: '18px 30px',
              borderRadius: 999,
              background: C.ink800,
              border: `1.5px solid ${C.ink600}`,
              boxShadow: `0 20px 60px rgba(0,0,0,0.5), 0 0 60px ${C.ok}22`,
              transform: `scale(${pop(frame, 4)})`,
              transformOrigin: 'left center',
            }}
          >
            <div style={{ width: 18, height: 18, borderRadius: 9, background: C.ok, boxShadow: `0 0 ${12 + 8 * Math.sin(frame / 4)}px ${C.ok}` }} />
            <div style={{ fontFamily: F.mono, fontWeight: 700, fontSize: 64, color: C.snow, width: 190, textAlign: 'right' }}>{ms} ms</div>
            <Label size={20} color={C.fog400}>
              round trip
            </Label>
          </div>
          <svg width={720} height={240} style={{ marginTop: 40, overflow: 'visible' }}>
            <defs>
              <linearGradient id="lat" x1="0" x2="0" y1="0" y2="1">
                <stop offset="0" stopColor={C.ok} stopOpacity="0.35" />
                <stop offset="1" stopColor={C.ok} stopOpacity="0" />
              </linearGradient>
            </defs>
            {[0, 1, 2, 3].map((i) => (
              <line key={i} x1={0} x2={720} y1={i * 60 + 30} y2={i * 60 + 30} stroke={C.ink600} strokeWidth={1} />
            ))}
            {(() => {
              const n = Math.max(2, Math.floor(pts.length * draw));
              const xy = pts.slice(0, n).map((v, i) => [(i / (pts.length - 1)) * 720, 220 - v * 12]);
              const line = xy.map(([x, y]) => `${x},${y}`).join(' ');
              const area = `0,240 ${line} ${xy[xy.length - 1][0]},240`;
              return (
                <>
                  <polygon points={area} fill="url(#lat)" />
                  <polyline points={line} fill="none" stroke={C.ok} strokeWidth={4} strokeLinejoin="round" strokeLinecap="round" />
                  <circle cx={xy[xy.length - 1][0]} cy={xy[xy.length - 1][1]} r={8} fill={C.ok} />
                </>
              );
            })()}
          </svg>
          <div style={{ fontFamily: F.mono, fontSize: 20, color: C.fog400, marginTop: 14, opacity: 0.8 }}>illustrative · typical home Wi-Fi</div>
        </div>
      </AbsoluteFill>
      <FeatureText kicker="Low latency" title="Feels wired." sub="WebSockets straight over your own Wi-Fi. No cloud, no account, no app store." exitAt={78} color={C.ok} width={800} />
    </AbsoluteFill>
  );
};

void easeInOut;
void clamp;
