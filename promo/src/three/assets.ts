import { useEffect, useMemo, useState } from 'react';
import { cancelRender, continueRender, delayRender, staticFile } from 'remotion';
import * as THREE from 'three';

const cache = new Map<string, Promise<HTMLImageElement>>();

const loadImage = (src: string) => {
  if (!cache.has(src)) {
    cache.set(
      src,
      new Promise<HTMLImageElement>((resolve, reject) => {
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => resolve(img);
        img.onerror = () => reject(new Error(`Could not load ${src}`));
        img.src = src;
      }),
    );
  }
  return cache.get(src)!;
};

/** Load an image from public/ and hold the render until it is decoded. */
export const useImage = (file: string | null) => {
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  const [handle] = useState(() => (file ? delayRender(`image ${file}`) : null));
  useEffect(() => {
    if (!file || handle === null) return;
    loadImage(staticFile(file))
      .then((i) => {
        setImg(i);
        continueRender(handle);
      })
      .catch((e) => cancelRender(e));
  }, [file, handle]);
  return img;
};

const roundRect = (ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) => {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
};
export { roundRect };

/**
 * Canvas texture of `w`x`h` px with rounded corners. `paint` draws the content;
 * change `key` to repaint (e.g. every frame for animated screens).
 */
export const useCanvasTexture = (
  w: number,
  h: number,
  radius: number,
  paint: (ctx: CanvasRenderingContext2D, w: number, h: number) => void,
  key: unknown,
) => {
  const { canvas, tex } = useMemo(() => {
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const tex = new THREE.CanvasTexture(canvas);
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.anisotropy = 8;
    return { canvas, tex };
  }, [w, h]);
  useMemo(() => {
    const ctx = canvas.getContext('2d')!;
    ctx.clearRect(0, 0, w, h);
    ctx.save();
    roundRect(ctx, 0, 0, w, h, radius);
    ctx.clip();
    paint(ctx, w, h);
    ctx.restore();
    tex.needsUpdate = true;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canvas, tex, key, radius]);
  return tex;
};

/** Draw an image to cover the given box. */
export const drawCover = (ctx: CanvasRenderingContext2D, img: HTMLImageElement, x: number, y: number, w: number, h: number) => {
  const s = Math.max(w / img.width, h / img.height);
  const iw = img.width * s;
  const ih = img.height * s;
  ctx.drawImage(img, x + (w - iw) / 2, y + (h - ih) / 2, iw, ih);
};

let glowTex: THREE.Texture | null = null;
/** Soft radial gradient used for fake bloom / light pools. */
export const getGlowTexture = () => {
  if (glowTex) return glowTex;
  const c = document.createElement('canvas');
  c.width = c.height = 256;
  const ctx = c.getContext('2d')!;
  const g = ctx.createRadialGradient(128, 128, 0, 128, 128, 128);
  g.addColorStop(0, 'rgba(255,255,255,1)');
  g.addColorStop(0.25, 'rgba(255,255,255,0.45)');
  g.addColorStop(0.6, 'rgba(255,255,255,0.1)');
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  glowTex = new THREE.CanvasTexture(c);
  return glowTex;
};
