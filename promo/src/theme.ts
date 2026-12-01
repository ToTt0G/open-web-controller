// Brand tokens from docs/brand.md (keep in sync with static/css/style.css).
import { continueRender, delayRender, staticFile } from 'remotion';

export const C = {
  ink950: '#07090D',
  ink900: '#0D1017',
  ink800: '#151A24',
  ink700: '#1E2533',
  ink600: '#2B3446',
  fog400: '#8A94A8',
  fog200: '#C9D1E0',
  snow: '#F4F6FB',
  volt: '#D4FF3A',
  voltInk: '#1A2000',
  p1: '#3B8BFF', // Azure
  p2: '#FF4D8D', // Rose
  p3: '#1FD6B4', // Teal
  p4: '#FF9A2E', // Tangerine
  a: '#5BE37D',
  b: '#FF5A5F',
  x: '#4DA3FF',
  y: '#FFD23F',
  ok: '#3DDC84',
  warn: '#FFB020',
  bad: '#FF5A5F',
} as const;

export const PLAYERS = [C.p1, C.p2, C.p3, C.p4];

const FALLBACK = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
export const F = {
  display: `Unbounded, ${FALLBACK}`,
  text: `Figtree, ${FALLBACK}`,
  mono: `"JetBrains Mono", ui-monospace, Menlo, monospace`,
};

export const REPO = 'github.com/ToTt0G/open-web-controller';

// Load the vendored brand fonts (copied by scripts/sync-assets.mjs) before the first frame.
const fonts: Array<[string, string, string]> = [
  ['Unbounded', 'fonts/unbounded-latin.woff2', '200 900'],
  ['Figtree', 'fonts/figtree-latin.woff2', '300 900'],
  ['JetBrains Mono', 'fonts/jetbrains-mono-latin.woff2', '100 800'],
];
if (typeof document !== 'undefined') {
  const handle = delayRender('brand fonts');
  Promise.all(
    fonts.map(([family, file, weight]) =>
      new FontFace(family, `url(${staticFile(file)}) format('woff2')`, { weight })
        .load()
        .then((f) => {
          (document.fonts as unknown as { add: (f: FontFace) => void }).add(f);
        })
        .catch(() => console.warn(`font ${family} missing, using fallback`)),
    ),
  ).finally(() => continueRender(handle));
}
