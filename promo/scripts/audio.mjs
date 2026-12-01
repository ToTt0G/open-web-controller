#!/usr/bin/env node
// Rebuild the soundtrack (public/audio/promo-mix.m4a) with audio/generate.py.
// --mux  also put it on the existing docs/media/demo.mp4 without re-rendering any frames
//        (video stream copied, faststart kept).
// Python: OWC_PYTHON, else a .venv next to/above the repo, else python3. Needs numpy + scipy.
import { execFileSync } from 'node:child_process';
import { existsSync, renameSync, rmSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');
const repo = resolve(root, '..');
const m4a = join(root, 'public/audio/promo-mix.m4a');

const python =
  process.env.OWC_PYTHON ||
  [join(repo, '.venv/bin/python'), join(repo, '../.venv/bin/python')].find((p) => existsSync(p)) ||
  'python3';

execFileSync(python, [join(root, 'audio/generate.py')], { stdio: 'inherit', cwd: root });

if (process.argv.includes('--mux')) {
  const video = join(repo, 'docs/media/demo.mp4');
  if (!existsSync(video)) throw new Error('docs/media/demo.mp4 missing; run `npm run render` first');
  const tmp = join(root, 'out/demo-mux.mp4');
  execFileSync(
    'ffmpeg',
    ['-y', '-loglevel', 'error', '-i', video, '-i', m4a, '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy', '-movflags', '+faststart', tmp],
    { stdio: 'inherit' },
  );
  rmSync(video);
  renameSync(tmp, video);
  console.log(`[audio] muxed into docs/media/demo.mp4 (${(statSync(video).size / 1e6).toFixed(2)} MB)`);
}
