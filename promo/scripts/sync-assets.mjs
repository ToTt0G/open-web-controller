// Copy the app's vendored fonts into promo/public/fonts so the video uses the exact brand fonts offline.
import { copyFileSync, existsSync, mkdirSync, readdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const src = resolve(here, '../../static/vendor/fonts');
const dst = resolve(here, '../public/fonts');
mkdirSync(dst, { recursive: true });
if (!existsSync(src)) {
  console.warn(`[sync] ${src} missing; the video will fall back to system fonts`);
  process.exit(0);
}
for (const f of readdirSync(src).filter((f) => f.endsWith('.woff2'))) {
  copyFileSync(join(src, f), join(dst, f));
  console.log(`[sync] fonts/${f}`);
}
