#!/usr/bin/env node
// Bundle once, render the promo, then encode the README deliverables:
//   docs/media/demo.mp4        1920x1080 30fps H.264 yuv420p +faststart, soundtrack AAC 192k (< 15 MB)
//   docs/media/demo.gif        silent 960px looping highlight (Scan. Sit. Play.), ffmpeg palettegen (< 8 MB)
//   docs/media/demo-poster.png end-card frame
// Usage: node scripts/render.mjs [all|mp4|gif]   (gif reuses out/promo-master.mp4)
// Env: REMOTION_GL (default swangle; try "angle" on a machine with a GPU), REMOTION_CONCURRENCY.
import { bundle } from '@remotion/bundler';
import { renderMedia, renderStill, selectComposition } from '@remotion/renderer';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');
const media = resolve(root, '../docs/media');
const out = join(root, 'out');
mkdirSync(media, { recursive: true });
mkdirSync(out, { recursive: true });

const mode = process.argv[2] || 'all';
const gl = process.env.REMOTION_GL || 'swangle';
const concurrency = Number(process.env.REMOTION_CONCURRENCY || 3);
const master = join(out, 'promo-master.mp4');
const POSTER_FRAME = 1078;
const GIF = { from: 7.3, dur: 7.4 }; // seconds: the "Scan. Sit. Play." beat

const mb = (f) => (statSync(f).size / 1e6).toFixed(2) + ' MB';
const ff = (args) => execFileSync('ffmpeg', ['-y', '-loglevel', 'error', ...args], { stdio: 'inherit' });

async function renderMaster() {
  const tmp = mkdtempSync(join(out, '.bundle-')); // removed in finally
  try {
    console.log('[render] bundling…');
    const serveUrl = await bundle({ entryPoint: join(root, 'src/index.ts'), outDir: tmp, publicDir: join(root, 'public') });
    const composition = await selectComposition({ serveUrl, id: 'Promo', chromiumOptions: { gl } });
    const t0 = Date.now();
    let last = -1;
    await renderMedia({
      serveUrl,
      composition,
      codec: 'h264',
      crf: 14,
      pixelFormat: 'yuv420p',
      outputLocation: master,
      concurrency,
      chromiumOptions: { gl },
      imageFormat: 'jpeg',
      jpegQuality: 95,
      onProgress: ({ progress }) => {
        const p = Math.floor(progress * 20);
        if (p !== last) {
          last = p;
          process.stdout.write(`\r[render] ${Math.round(progress * 100)}%   `);
        }
      },
    });
    console.log(`\n[render] master ${mb(master)} in ${((Date.now() - t0) / 1000).toFixed(0)} s`);
    const poster = join(media, 'demo-poster.png');
    await renderStill({ serveUrl, composition, output: poster, frame: POSTER_FRAME, chromiumOptions: { gl }, imageFormat: 'png' });
    console.log(`[render] demo-poster.png ${mb(poster)}`);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
}

const soundtrack = join(root, 'public/audio/promo-mix.m4a');

function encodeMp4() {
  const dst = join(media, 'demo.mp4');
  // Audio: copy the soundtrack's AAC stream as-is (no second lossy encode); `npm run audio` rebuilds it.
  const audio = existsSync(soundtrack) ? ['-i', soundtrack, '-map', '0:v:0', '-map', '1:a:0', '-c:a', 'copy'] : ['-an'];
  for (const crf of [20, 23, 26]) {
    ff(['-i', master, ...audio, '-c:v', 'libx264', '-preset', 'slow', '-crf', String(crf), '-pix_fmt', 'yuv420p', '-profile:v', 'high', '-movflags', '+faststart', dst]);
    console.log(`[render] demo.mp4 crf ${crf}: ${mb(dst)}`);
    if (statSync(dst).size < 15e6) return;
  }
}

function encodeGif() {
  const dst = join(media, 'demo.gif');
  const pal = join(out, 'palette.png');
  for (const [w, fps] of [
    [960, 15],
    [960, 12],
    [800, 12],
  ]) {
    const base = `fps=${fps},scale=${w}:-1:flags=lanczos`;
    ff(['-ss', String(GIF.from), '-t', String(GIF.dur), '-i', master, '-vf', `${base},palettegen=max_colors=192:stats_mode=diff`, pal]);
    ff(['-ss', String(GIF.from), '-t', String(GIF.dur), '-i', master, '-i', pal, '-lavfi', `${base}[x];[x][1:v]paletteuse=dither=sierra2_4a:diff_mode=rectangle`, '-loop', '0', dst]);
    console.log(`[render] demo.gif ${w}px@${fps}: ${mb(dst)}`);
    if (statSync(dst).size < 8e6) break;
  }
  rmSync(pal, { force: true });
}

if (mode === 'all' || mode === 'mp4') {
  await renderMaster();
  encodeMp4();
}
if (mode === 'all' || mode === 'gif') {
  if (!existsSync(master)) throw new Error('out/promo-master.mp4 missing; run `npm run render:mp4` first');
  encodeGif();
}
console.log('[render] done');
