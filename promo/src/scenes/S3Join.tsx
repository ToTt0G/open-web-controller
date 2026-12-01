import { ThreeCanvas } from '@remotion/three';
import React from 'react';
import { AbsoluteFill, interpolate, random, useCurrentFrame, useVideoConfig } from 'remotion';
import * as THREE from 'three';
import { clamp, easeIn, easeInOut, easeOut, lerp, pop, prog } from '../anim';
import { C, F, PLAYERS } from '../theme';
import { roundRect, useCanvasTexture } from '../three/assets';
import { GL_PROPS, Glow, Phone, Studio, TV, useShotTexture } from '../three/Devices';
import { Backdrop, Dust, Label, QuadRing } from '../ui/primitives';

// Scan. Sit. Play.  ~220 frames.
import T from '../timings.json';

const EV = T.scenes.join.events;
const T_SCAN = EV.scan;
const T_SIT = EV.sit;
const T_PLAY = EV.play;
const JOIN = EV.join; // when each player lands in its slot

const ROW_Y = -1.72;
const ROW_Z = 1.9;
const ROW_X = [-0.45, 0.9, 2.25, 3.6];

/** Procedural camera viewfinder pointed at a QR code. */
const useScannerTexture = (lock: number) =>
  useCanvasTexture(
    946,
    2048,
    92,
    (ctx, w, h) => {
      const g = ctx.createLinearGradient(0, 0, 0, h);
      g.addColorStop(0, '#1b2230');
      g.addColorStop(1, '#0b0e14');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      // fake QR
      const qs = 520;
      const qx = (w - qs) / 2;
      const qy = h * 0.36;
      ctx.fillStyle = '#e9edf5';
      roundRect(ctx, qx - 30, qy - 30, qs + 60, qs + 60, 24);
      ctx.fill();
      const n = 25;
      const cell = qs / n;
      ctx.fillStyle = '#0d1017';
      for (let y = 0; y < n; y++)
        for (let x = 0; x < n; x++) {
          const finder = (x < 7 && y < 7) || (x > n - 8 && y < 7) || (x < 7 && y > n - 8);
          if (finder) {
            const fx = x < 7 ? x : x - (n - 7);
            const fy = y < 7 ? y : y - (n - 7);
            const ring = fx === 0 || fx === 6 || fy === 0 || fy === 6;
            const core = fx >= 2 && fx <= 4 && fy >= 2 && fy <= 4;
            if (ring || core) ctx.fillRect(qx + x * cell, qy + y * cell, cell + 0.5, cell + 0.5);
          } else if (random(`qr${x}-${y}`) > 0.52) ctx.fillRect(qx + x * cell, qy + y * cell, cell + 0.5, cell + 0.5);
        }
      // brackets
      const pad = 70 - lock * 26;
      const L = 110;
      ctx.strokeStyle = C.volt;
      ctx.lineWidth = 16;
      ctx.lineCap = 'round';
      const bx0 = qx - pad;
      const by0 = qy - pad;
      const bx1 = qx + qs + pad;
      const by1 = qy + qs + pad;
      const corner = (x: number, y: number, dx: number, dy: number) => {
        ctx.beginPath();
        ctx.moveTo(x, y + dy * L);
        ctx.lineTo(x, y);
        ctx.lineTo(x + dx * L, y);
        ctx.stroke();
      };
      corner(bx0, by0, 1, 1);
      corner(bx1, by0, -1, 1);
      corner(bx0, by1, 1, -1);
      corner(bx1, by1, -1, -1);
      // caption
      ctx.fillStyle = lock > 0.9 ? C.volt : '#c9d1e0';
      ctx.font = '600 56px Figtree, sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(lock > 0.9 ? 'Open Web Controller' : 'Scanning…', w / 2, qy + qs + 230);
      if (lock > 0.9) {
        ctx.fillStyle = '#8a94a8';
        ctx.font = '500 40px "JetBrains Mono", monospace';
        ctx.fillText('Tap to join', w / 2, qy + qs + 300);
      }
    },
    Math.round(lock * 10),
  );

export const S3Join: React.FC = () => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  // lobby-N = the TV after N phones joined (captured by capture-shots.mjs)
  const lobbies = [
    useShotTexture('shots/lobby-0.jpg', 2048, 1152, 0),
    useShotTexture('shots/lobby-1.jpg', 2048, 1152, 0),
    useShotTexture('shots/lobby-2.jpg', 2048, 1152, 0),
    useShotTexture('shots/lobby-3.jpg', 2048, 1152, 0),
    useShotTexture('shots/lobby.png', 2048, 1152, 0),
  ];
  const pad = useShotTexture('shots/controller-landscape.png', 2048, 946, 92);
  const lock = prog(frame, 62, 74);
  const scanner = useScannerTexture(lock);

  // camera: slow dolly + exit push into TV
  const exit = prog(frame, 200, 222, easeIn);
  const camZ = interpolate(frame, [0, 200], [11.5, 10.2], { ...clamp, easing: easeInOut }) - exit * 6;
  const camX = interpolate(frame, [0, 200], [1.3, 0.75], { ...clamp, easing: easeInOut }) + exit * 0.6;

  // TV
  const tvIn = pop(frame, 0, { damping: 22, stiffness: 60 });
  const joinedCount = JOIN.filter((t) => frame >= t).length;
  const lobby = lobbies[joinedCount];
  const tvGlow = joinedCount ? PLAYERS[joinedCount - 1] : C.p1;
  const tvFlash = JOIN.reduce((a, t) => a + Math.max(0, 1 - Math.abs(frame - t - 3) / 6), 0);

  // P1 hero phone path
  const fly = pop(frame, 22, { damping: 20, stiffness: 55 });
  const turn = pop(frame, T_SIT - 4, { damping: 14, stiffness: 90 });
  const toRow = pop(frame, JOIN[0] - 10, { damping: 18, stiffness: 70 });
  const hover: [number, number, number] = [lerp(6.5, 2.9, fly), lerp(-4.5, 0.0, fly), lerp(4, 2.6, fly)];
  const p1pos: [number, number, number] = [lerp(hover[0], ROW_X[0], toRow), lerp(hover[1], ROW_Y, toRow), lerp(hover[2], ROW_Z, toRow)];
  const rotZ = -turn * (Math.PI / 2);
  const p1rotY = lerp(lerp(-1.1, -0.55, fly), 0.12, toRow);
  const p1scale = lerp(0.74, 0.54, toRow);
  const portraitVisible = rotZ > -Math.PI / 4;

  // scan beam across the TV
  const beam = prog(frame, 50, 70, easeInOut);
  const beamOn = frame >= 48 && frame <= 74;

  const words = [
    { t: 'Scan.', at: T_SCAN },
    { t: 'Sit.', at: T_SIT },
    { t: 'Play.', at: T_PLAY },
  ];
  const active = words.filter((w) => frame >= w.at).length - 1;
  const ringLit = PLAYERS.map((_, i) => prog(frame, JOIN[i], JOIN[i] + 8));

  return (
    <AbsoluteFill>
      <Backdrop glow={tvGlow} glowStrength={0.22 + tvFlash * 0.15}>
        <Dust count={20} seed="j" opacity={0.25} />
      </Backdrop>
      <AbsoluteFill style={{ opacity: 1 - prog(frame, 212, 222) }}>
        <ThreeCanvas width={width} height={height} camera={{ fov: 32, position: [camX, 0.1, camZ] }} gl={GL_PROPS}>
          <Studio rimA={C.p1} rimB={tvGlow} shadowY={-2.45} shadowX={1.6} shadowW={8} shadowOpacity={0.6} />
          <group position={[1.15, 0.62, lerp(-5, 0, tvIn)]} rotation={[0, -0.14, 0]} scale={0.76}>
            <TV screen={lobby} glow={tvGlow} brightness={Math.min(1, prog(frame, 4, 16) + tvFlash * 0.15)} />
            {beamOn && (
              <>
                <mesh position={[0, lerp(1.8, -1.8, beam), 0.08]}>
                  <planeGeometry args={[6.4, 0.05]} />
                  <meshBasicMaterial color={C.volt} toneMapped={false} transparent opacity={0.9} />
                </mesh>
                <Glow color={C.volt} size={[7.5, 0.9]} opacity={0.7} position={[0, lerp(1.8, -1.8, beam), 0.09]} />
              </>
            )}
          </group>
          {/* hero phone (player 1) */}
          <group position={p1pos} rotation={[0.05, p1rotY, rotZ]} scale={p1scale}>
            {portraitVisible ? (
              <Phone portrait screen={scanner} glow={C.p1} glowOpacity={0.5} />
            ) : (
              <group rotation={[0, 0, Math.PI / 2]}>
                <Phone screen={pad} glow={C.p1} glowOpacity={0.7 + 0.6 * Math.max(0, 1 - Math.abs(frame - JOIN[0] - 3) / 8)} />
              </group>
            )}
          </group>
          {/* players 2-4 fly in */}
          {[1, 2, 3].map((i) => {
            const s = pop(frame, JOIN[i] - 12, { damping: 16, stiffness: 80 });
            if (s <= 0.001) return null;
            const bounce = frame > T_PLAY ? Math.max(0, Math.sin(((frame - T_PLAY - i * 4) / 9) * Math.PI)) * 0.08 * (frame - T_PLAY - i * 4 < 9 ? 1 : 0) : 0;
            return (
              <Phone
                key={i}
                screen={pad}
                glow={PLAYERS[i]}
                glowOpacity={0.6 + 0.8 * Math.max(0, 1 - Math.abs(frame - JOIN[i] - 3) / 8)}
                position={[lerp(ROW_X[i] + 2.5, ROW_X[i], s), lerp(-4.5, ROW_Y, s) + bounce, lerp(4.5, ROW_Z, s)]}
                rotation={[lerp(-0.8, 0.05, s), lerp(-0.9, 0.12 - i * 0.03, s), lerp(0.5, 0, s)]}
                scale={0.54}
              />
            );
          })}
        </ThreeCanvas>
      </AbsoluteFill>

      {/* kinetic words */}
      <AbsoluteFill style={{ justifyContent: 'center', paddingLeft: 130, flexDirection: 'column', gap: 6, opacity: 1 - prog(frame, 204, 216) }}>
        {words.map((w, i) => {
          const s = pop(frame, w.at, { damping: 13, stiffness: 180 });
          const isActive = i === active;
          return (
            <div key={w.t} style={{ display: 'flex', alignItems: 'center', gap: 26, height: 150 }}>
              <div
                style={{
                  fontFamily: F.display,
                  fontWeight: 800,
                  fontSize: 132,
                  letterSpacing: '-0.03em',
                  color: isActive ? C.snow : C.ink600,
                  transform: `translateX(${(1 - s) * -80}px) scale(${0.85 + 0.15 * s})`,
                  transformOrigin: 'left center',
                  opacity: Math.min(1, s * 1.3),
                  textShadow: isActive ? `0 0 40px ${PLAYERS[i]}55` : 'none',
                }}
              >
                {w.t}
              </div>
            </div>
          );
        })}
        <div style={{ marginTop: 34, display: 'flex', alignItems: 'center', gap: 22, opacity: prog(frame, JOIN[0], JOIN[0] + 10) }}>
          <QuadRing size={64} lit={ringLit} draw={ringLit.map((l) => Math.max(l, 0.0001) && 1)} />
          <div>
            <div style={{ fontFamily: F.display, fontWeight: 700, fontSize: 36, color: C.snow }}>
              {joinedCount} / 4 players
            </div>
            <Label size={18}>One phone each · couch co-op</Label>
          </div>
        </div>
      </AbsoluteFill>
      <AbsoluteFill style={{ background: tvGlow, opacity: tvFlash * 0.06, mixBlendMode: 'screen' }} />
    </AbsoluteFill>
  );
};

export const S3_FRAMES = 222;
void THREE;
void easeOut;
