import { ThreeCanvas } from '@remotion/three';
import React from 'react';
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from 'remotion';
import { clamp, easeIn, easeInOut, pop, prog } from '../anim';
import { C } from '../theme';
import { GL_PROPS, Phone, Studio, useRingTexture, useShotTexture } from '../three/Devices';
import { Backdrop, Dust, Words } from '../ui/primitives';

// 0 - 110: a phone drifts out of the dark, screen flickers on, two lines of kinetic type.
export const S1ColdOpen: React.FC = () => {
  const frame = useCurrentFrame();
  const { width, height } = useVideoConfig();
  const screen = useShotTexture('shots/controller-landscape.png', 2048, 946, 92);
  const ring = useRingTexture();

  const arrive = pop(frame, 4, { damping: 26, stiffness: 40, mass: 1.4 });
  const on = prog(frame, 22, 34);
  const flicker = frame >= 22 && frame < 34 ? (Math.sin(frame * 2.7) > 0.2 ? 1 : 0.35) : 1;
  const brightness = on * flicker;
  const exit = prog(frame, 92, 110, easeIn);

  const spinY = interpolate(arrive, [0, 1], [-2.6, -0.42]) + Math.sin(frame / 34) * 0.06 + exit * 0.9;
  const tiltX = interpolate(arrive, [0, 1], [0.7, 0.16]) + Math.sin(frame / 27) * 0.03;
  const z = interpolate(arrive, [0, 1], [-9, 0]) + exit * 5.5;
  const y = Math.sin(frame / 22) * 0.06 - 0.05;
  const camX = interpolate(frame, [0, 110], [0.5, -0.2], { ...clamp, easing: easeInOut });

  const fadeIn = prog(frame, 0, 14);
  const flash = interpolate(frame, [104, 108, 112], [0, 0.9, 0], clamp);

  return (
    <AbsoluteFill>
      <Backdrop glow={C.p1} glowStrength={0.28 * brightness} />
      <AbsoluteFill style={{ opacity: fadeIn }}>
        <Dust count={36} opacity={0.4} />
        <ThreeCanvas width={width} height={height} camera={{ fov: 32, position: [camX, 0.15, 7.2] }} gl={GL_PROPS}>
          <Studio shadowY={-1.35} shadowX={1.55} shadowW={4.6} shadowOpacity={0.75 * arrive} />
          <Phone
            screen={screen}
            backMark={ring}
            brightness={brightness}
            glowOpacity={0.55}
            position={[1.55, y, z]}
            rotation={[tiltX, spinY, 0.04]}
            scale={1.55}
          />
        </ThreeCanvas>
      </AbsoluteFill>
      <AbsoluteFill style={{ justifyContent: 'center', paddingLeft: 150, gap: 18, flexDirection: 'column' }}>
        <div style={{ width: 760 }}>
          <Words text="No spare controllers?" start={16} size={74} exitAt={88} />
        </div>
        <div style={{ width: 760 }}>
          <Words text="Grab a phone." start={50} size={74} color={C.snow} accent={{ 2: C.p1 }} exitAt={90} />
        </div>
      </AbsoluteFill>
      <AbsoluteFill style={{ background: '#fff', opacity: flash, mixBlendMode: 'overlay' }} />
    </AbsoluteFill>
  );
};
