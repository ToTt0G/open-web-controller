import { Environment, Lightformer, RoundedBox } from '@react-three/drei';
import React, { useMemo } from 'react';
import * as THREE from 'three';
import { C, PLAYERS } from '../theme';
import { drawCover, getGlowTexture, useCanvasTexture, useImage } from './assets';

type Vec3 = [number, number, number];

/** Additive glow card (fake bloom). */
export const Glow: React.FC<{ color: string; size: number | [number, number]; opacity?: number; position?: Vec3; rotation?: Vec3 }> = ({
  color,
  size,
  opacity = 1,
  position = [0, 0, 0],
  rotation = [0, 0, 0],
}) => {
  const [w, h] = Array.isArray(size) ? size : [size, size];
  return (
    <mesh position={position} rotation={rotation} renderOrder={-1}>
      <planeGeometry args={[w, h]} />
      <meshBasicMaterial
        map={getGlowTexture()}
        color={color}
        transparent
        opacity={opacity}
        blending={THREE.AdditiveBlending}
        depthWrite={false}
        toneMapped={false}
      />
    </mesh>
  );
};

/** Screen texture from a screenshot in public/. */
export const useShotTexture = (file: string, w: number, h: number, radius: number, overlay?: (ctx: CanvasRenderingContext2D, w: number, h: number) => void, key: unknown = 0) => {
  const img = useImage(file);
  return useCanvasTexture(
    w,
    h,
    radius,
    (ctx, W, H) => {
      ctx.fillStyle = C.ink900;
      ctx.fillRect(0, 0, W, H);
      if (img) drawCover(ctx, img, 0, 0, W, H);
      overlay?.(ctx, W, H);
    },
    `${img ? img.src : 'none'}|${String(key)}`,
  );
};

const bodyMat = { color: '#1A1F2A', metalness: 0.75, roughness: 0.28, clearcoat: 1, clearcoatRoughness: 0.15, envMapIntensity: 1.3 };

/**
 * A phone. Landscape: long side on x. `screen` is any texture with the right aspect.
 * Screen sizes: landscape 2.0 x 0.924, portrait 0.924 x 2.0 (844x390 aspect).
 */
export const Phone: React.FC<{
  screen: THREE.Texture;
  portrait?: boolean;
  glow?: string;
  glowOpacity?: number;
  brightness?: number;
  position?: Vec3;
  rotation?: Vec3;
  scale?: number;
  backMark?: THREE.Texture | null;
  children?: React.ReactNode;
}> = ({ screen, portrait = false, glow = C.p1, glowOpacity = 0.6, brightness = 1, position, rotation, scale = 1, backMark, children }) => {
  const sw = portrait ? 0.924 : 2.0;
  const sh = portrait ? 2.0 : 0.924;
  const bw = sw + 0.09;
  const bh = sh + 0.09;
  const d = 0.085;
  const col = useMemo(() => new THREE.Color(brightness, brightness, brightness), [brightness]);
  return (
    <group position={position} rotation={rotation} scale={scale}>
      <Glow color={glow} size={[bw * 2.6, bh * 2.6]} opacity={glowOpacity * brightness} position={[0, 0, -0.25]} />
      <RoundedBox args={[bw, bh, d]} radius={0.04} smoothness={4} castShadow>
        <meshPhysicalMaterial {...bodyMat} />
      </RoundedBox>
      {/* bezel ring highlight */}
      <mesh position={[0, 0, d / 2 + 0.0005]}>
        <planeGeometry args={[sw + 0.035, sh + 0.035]} />
        <meshBasicMaterial color="#05070A" />
      </mesh>
      <mesh position={[0, 0, d / 2 + 0.001]}>
        <planeGeometry args={[sw, sh]} />
        <meshBasicMaterial map={screen} color={col} transparent toneMapped={false} />
      </mesh>
      {/* glass reflection layer */}
      <mesh position={[0, 0, d / 2 + 0.002]}>
        <planeGeometry args={[sw, sh]} />
        <meshPhysicalMaterial color="#ffffff" metalness={1} roughness={0.04} transparent opacity={0.07} envMapIntensity={2} depthWrite={false} />
      </mesh>
      {backMark && (
        <mesh position={[0, 0, -d / 2 - 0.001]} rotation={[0, Math.PI, 0]}>
          <planeGeometry args={[0.42, 0.42]} />
          <meshBasicMaterial map={backMark} transparent toneMapped={false} />
        </mesh>
      )}
      {/* camera bump */}
      <RoundedBox
        args={portrait ? [0.3, 0.3, 0.03] : [0.3, 0.3, 0.03]}
        radius={0.06}
        position={portrait ? [-0.26, sh / 2 - 0.22, -d / 2 - 0.012] : [sw / 2 - 0.22, sh / 2 - 0.22, -d / 2 - 0.012]}
      >
        <meshPhysicalMaterial {...bodyMat} color="#141821" />
      </RoundedBox>
      {children}
    </group>
  );
};

/** A TV. Screen is 16:9, 6.4 wide. */
export const TV: React.FC<{ screen: THREE.Texture; position?: Vec3; rotation?: Vec3; scale?: number; brightness?: number; glow?: string }> = ({
  screen,
  position,
  rotation,
  scale = 1,
  brightness = 1,
  glow = C.p1,
}) => {
  const sw = 6.4;
  const sh = 3.6;
  const col = useMemo(() => new THREE.Color(brightness, brightness, brightness), [brightness]);
  return (
    <group position={position} rotation={rotation} scale={scale}>
      <Glow color={glow} size={[sw * 1.9, sh * 2.2]} opacity={0.45 * brightness} position={[0, 0, -0.4]} />
      <RoundedBox args={[sw + 0.12, sh + 0.12, 0.12]} radius={0.03} smoothness={3}>
        <meshPhysicalMaterial {...bodyMat} color="#11151D" />
      </RoundedBox>
      <mesh position={[0, 0, 0.0605]}>
        <planeGeometry args={[sw, sh]} />
        <meshBasicMaterial map={screen} color={col} toneMapped={false} />
      </mesh>
      <mesh position={[0, 0, 0.062]}>
        <planeGeometry args={[sw, sh]} />
        <meshPhysicalMaterial color="#ffffff" metalness={1} roughness={0.05} transparent opacity={0.05} depthWrite={false} />
      </mesh>
      {/* stand */}
      <mesh position={[0, -sh / 2 - 0.35, -0.1]}>
        <boxGeometry args={[0.18, 0.6, 0.08]} />
        <meshPhysicalMaterial {...bodyMat} />
      </mesh>
      <RoundedBox args={[2.2, 0.06, 0.7]} radius={0.02} position={[0, -sh / 2 - 0.66, -0.1]}>
        <meshPhysicalMaterial {...bodyMat} />
      </RoundedBox>
    </group>
  );
};

/** Lighting + reflection environment shared by every 3D shot. */
/** WebGL settings for every ThreeCanvas (software GL in headless Chrome: keep it cheap). */
export const GL_PROPS = { antialias: false, powerPreference: 'high-performance' as const };

/** Soft floor shadow (a dark radial pool): much cheaper than ContactShadows under software GL. */
export const BlobShadow: React.FC<{ y: number; x?: number; z?: number; w?: number; d?: number; opacity?: number }> = ({ y, x = 0, z = 0, w = 6, d = 2.2, opacity = 0.6 }) => (
  <mesh position={[x, y, z]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={-2}>
    <planeGeometry args={[w, d]} />
    <meshBasicMaterial map={getGlowTexture()} color="#000000" transparent opacity={opacity} depthWrite={false} />
  </mesh>
);

export const Studio: React.FC<{ rimA?: string; rimB?: string; shadowY?: number | null; shadowOpacity?: number; shadowX?: number; shadowW?: number }> = ({
  rimA = C.p1,
  rimB = C.p2,
  shadowY = null,
  shadowOpacity = 0.55,
  shadowX = 0,
  shadowW = 6,
}) => (
  <>
    <ambientLight intensity={0.25} />
    <directionalLight position={[3, 5, 6]} intensity={1.6} />
    <pointLight position={[-5, 1, 2]} intensity={30} color={rimA} distance={14} />
    <pointLight position={[5, -1, 2]} intensity={30} color={rimB} distance={14} />
    <Environment resolution={128} frames={1}>
      <Lightformer form="rect" intensity={3} position={[0, 5, 3]} scale={[10, 3, 1]} target={[0, 0, 0]} />
      <Lightformer form="rect" intensity={4} color={rimA} position={[-6, 0, 1]} scale={[2, 8, 1]} target={[0, 0, 0]} />
      <Lightformer form="rect" intensity={4} color={rimB} position={[6, 0, 1]} scale={[2, 8, 1]} target={[0, 0, 0]} />
      <Lightformer form="ring" intensity={2} color={C.snow} position={[0, 0, 8]} scale={4} target={[0, 0, 0]} />
    </Environment>
    {shadowY !== null && <BlobShadow y={shadowY} x={shadowX} w={shadowW} d={shadowW * 0.38} opacity={shadowOpacity} />}
  </>
);

/** Quadrant ring painted on a canvas texture (for 3D use). */
export const useRingTexture = (lit: number[] = [1, 1, 1, 1], key: unknown = 0) =>
  useCanvasTexture(
    512,
    512,
    0,
    (ctx) => {
      const r = 190;
      const gap = (14 * Math.PI) / 180;
      const quads: Array<[number, number]> = [
        [Math.PI, 1.5 * Math.PI],
        [1.5 * Math.PI, 2 * Math.PI],
        [0.5 * Math.PI, Math.PI],
        [0, 0.5 * Math.PI],
      ];
      ctx.lineCap = 'round';
      ctx.lineWidth = 58;
      quads.forEach(([a0, a1], i) => {
        ctx.strokeStyle = C.ink600;
        ctx.beginPath();
        ctx.arc(256, 256, r, a0 + gap / 2, a1 - gap / 2);
        ctx.stroke();
        ctx.globalAlpha = lit[i] ?? 1;
        ctx.strokeStyle = PLAYERS[i];
        ctx.shadowColor = PLAYERS[i];
        ctx.shadowBlur = 30;
        ctx.beginPath();
        ctx.arc(256, 256, r, a0 + gap / 2, a1 - gap / 2);
        ctx.stroke();
        ctx.shadowBlur = 0;
        ctx.globalAlpha = 1;
      });
      ctx.fillStyle = C.volt;
      ctx.beginPath();
      ctx.arc(256, 256, 46, 0, Math.PI * 2);
      ctx.fill();
    },
    key,
  );
