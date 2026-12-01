#!/usr/bin/env node
// Capture the real UI into promo/public/shots/*.png for the promo video.
//
// Starts `app.py --backend demo --no-https` on a free-ish port, drives it with
// Playwright (chromium from ~/.cache/ms-playwright), writes:
//   public/shots/controller-landscape.png  844x390 @3x
//   public/shots/controller-portrait.png   390x844 @3x
//   public/shots/settings.png              844x390 @3x (settings sheet open)
//   public/shots/lobby.png                 1920x1080 @1x (3 phones connected)
//
// Env overrides: OWC_PYTHON (python binary), OWC_URL (use an already running
// server instead of starting one), CHROMIUM_PATH, OWC_PORT (default 5088).
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = dirname(fileURLToPath(import.meta.url));
const repo = resolve(here, '..');
const outDir = join(here, 'public', 'shots');
mkdirSync(outDir, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Replace the machine's real LAN address with a neutral example (192.168.1.42) in text and QR codes,
// so captures never publish the capturing machine's network details. OWC_MASK_IP=0 disables.
const MASK = process.env.OWC_MASK_IP !== '0';
const IP_RE = /\b(?:\d{1,3})([.-])(?:\d{1,3})\1(?:\d{1,3})\1(?:\d{1,3})\b/g;
const maskIp = (s) => s.replace(IP_RE, (_m, sep) => ['192', '168', '1', '42'].join(sep));

async function maskPage(page) {
  if (!MASK) return;
  await page.evaluate((src) => {
    const re = new RegExp(src, 'g');
    const fix = (s) => s.replace(re, (_m, sep) => ['192', '168', '1', '42'].join(sep));
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const n = walker.currentNode;
      if (re.test(n.nodeValue)) n.nodeValue = fix(n.nodeValue);
      re.lastIndex = 0;
    }
    for (const el of document.querySelectorAll('a[href], [title], input[value]')) {
      for (const a of ['href', 'title', 'value']) if (el.getAttribute(a)) el.setAttribute(a, fix(el.getAttribute(a)));
    }
  }, IP_RE.source);
}

/** Rewrite LAN addresses in HTML/JSON responses before any script sees them (covers client-side QR codes). */
// Used for the lobby (TV) page only; it renders the join URL and QR codes but connects to its own origin.
async function maskContext(ctx) {
  if (!MASK) return ctx;
  await ctx.route(
    (url) => !url.pathname.startsWith('/socket.io'),
    async (route) => {
      const type = route.request().resourceType();
      if (!['document', 'xhr', 'fetch'].includes(type)) return route.continue();
      try {
        const res = await route.fetch();
        const ct = res.headers()['content-type'] || '';
        if (!/html|json|text/.test(ct)) return route.fulfill({ response: res });
        return route.fulfill({ response: res, body: maskIp(await res.text()) });
      } catch {
        return route.continue();
      }
    },
  );
  return ctx;
}

// Keeps hiding the "Demo mode" badge even if the page renders it late.
const HIDE_DEMO_INIT = () => {
  const run = () => {
    for (const el of document.querySelectorAll('body *')) {
      const t = (el.textContent || '').trim();
      if (!/^demo mode/i.test(t) || t.length > 90) continue;
      const p = el.parentElement;
      const outer = p && /^demo mode/i.test((p.textContent || '').trim()) && (p.textContent || '').trim().length < 90;
      if (!outer) el.style.visibility = 'hidden';
    }
  };
  document.addEventListener('DOMContentLoaded', () => {
    run();
    new MutationObserver(run).observe(document.body, { subtree: true, childList: true, characterData: true });
  });
};

/** Hide the "Demo mode" notice (the capture server runs the demo backend). Hides only the smallest wrapper. */
async function hideDemoBanner(page) {
  await page
    .evaluate(() => {
      const hits = [...document.querySelectorAll('body *')].filter((el) => {
        const t = (el.textContent || '').trim();
        return /^demo mode/i.test(t) && t.length < 90;
      });
      for (const el of hits) {
        const p = el.parentElement;
        const outer = p && /^demo mode/i.test((p.textContent || '').trim()) && (p.textContent || '').trim().length < 90;
        if (!outer) el.style.visibility = 'hidden';
      }
    })
    .catch(() => {});
}


function findPython() {
  if (process.env.OWC_PYTHON) return process.env.OWC_PYTHON;
  for (const c of [join(repo, '.venv/bin/python'), join(repo, '../.venv/bin/python')]) {
    if (existsSync(c)) return c;
  }
  return 'python3';
}

function findChromium() {
  if (process.env.CHROMIUM_PATH) return process.env.CHROMIUM_PATH;
  const base = join(homedir(), '.cache', 'ms-playwright');
  if (!existsSync(base)) return undefined;
  const dirs = readdirSync(base).filter((d) => d.startsWith('chromium-')).sort().reverse();
  for (const d of dirs) {
    for (const sub of ['chrome-linux64/chrome', 'chrome-linux/chrome', 'chrome-mac/Chromium.app/Contents/MacOS/Chromium']) {
      const p = join(base, d, sub);
      if (existsSync(p)) return p;
    }
  }
  return undefined; // let playwright-core resolve its own
}

async function waitFor(url, timeoutMs = 30000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    try {
      const r = await fetch(url);
      if (r.ok) return;
    } catch {}
    await sleep(400);
  }
  throw new Error(`Server did not answer ${url} within ${timeoutMs} ms`);
}

const hideDemo = async (ctx) => {
  if (process.env.OWC_SHOW_DEMO !== '1') await ctx.addInitScript(HIDE_DEMO_INIT);
  return ctx;
};

let server;
let base = process.env.OWC_URL;
if (!base) {
  const port = process.env.OWC_PORT || '5088';
  base = `http://127.0.0.1:${port}`;
  const py = findPython();
  console.log(`[capture] starting ${py} app.py --backend demo --no-https --port ${port}`);
  server = spawn(py, ['app.py', '--backend', 'demo', '--no-https', '--port', port, '--no-open', '--no-qr'], {
    cwd: repo,
    stdio: ['ignore', 'pipe', 'pipe'],
    env: { ...process.env, PYTHONUNBUFFERED: '1' },
  });
  let log = '';
  server.stdout.on('data', (d) => (log += d));
  server.stderr.on('data', (d) => (log += d));
  server.on('exit', (code) => {
    if (code) console.error(`[capture] server exited ${code}\n${log.slice(-2000)}`);
  });
}

const stop = () => server && !server.killed && server.kill('SIGTERM');
process.on('exit', stop);

const browser = await chromium.launch({ executablePath: findChromium(), args: ['--no-sandbox'] });
try {
  await waitFor(`${base}/status`);
  console.log(`[capture] server up at ${base}`);

  // Phones are NOT response-masked: the page may embed the server address it connects to.
  const phone = async (viewport) =>
    hideDemo(await browser.newContext({
      viewport,
      deviceScaleFactor: 3,
      isMobile: true,
      hasTouch: true,
      colorScheme: 'dark',
      reducedMotion: 'reduce',
      userAgent:
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1',
    }));

  const settle = async (page) => {
    await page.waitForLoadState('networkidle').catch(() => {});
    await page.evaluate(() => document.fonts && document.fonts.ready).catch(() => {});
    await sleep(1500);
  };

  // Dismiss first-run tips / install nags and hide the demo-mode banner so the shot shows the pad itself.
  const tidy = async (page) => {
    for (let i = 0; i < 4; i++) {
      const b = page.getByRole('button', { name: /^(skip|got it|close|dismiss|not now|later|play|ok|✕)$/i });
      const n = await b.count();
      let clicked = false;
      for (let j = 0; j < n; j++) {
        const el = b.nth(j);
        if (await el.isVisible().catch(() => false)) {
          await el.click({ force: true, timeout: 1500 }).catch(() => {});
          clicked = true;
        }
      }
      if (!clicked) break;
      await sleep(450);
    }
    await hideDemoBanner(page);
    await sleep(500);
  };

  // Landscape controller (first phone in = Player 1), then the settings sheet.
  const land = await phone({ width: 844, height: 390 });
  const lp = await land.newPage();
  await lp.goto(`${base}/`);
  await settle(lp);
  await tidy(lp);
  await maskPage(lp);
  await lp.screenshot({ path: join(outDir, 'controller-landscape.png') });
  console.log('[capture] controller-landscape.png');

  const btn = lp.locator('#settings-btn, [aria-label*="settings" i], [data-action="settings"], [aria-controls*="settings" i]').first();
  if (await btn.count()) {
    await btn.click({ force: true }).catch(() => {});
    await sleep(900);
  }
  await maskPage(lp);
  await lp.screenshot({ path: join(outDir, 'settings.png') });
  console.log('[capture] settings.png');
  await land.close();
  await sleep(600);

  // Portrait controller (slot 1 is free again)
  const port = await phone({ width: 390, height: 844 });
  const pp = await port.newPage();
  await pp.goto(`${base}/`);
  await settle(pp);
  await tidy(pp);
  await maskPage(pp);
  await pp.screenshot({ path: join(outDir, 'controller-portrait.png') });
  console.log('[capture] controller-portrait.png');
  await port.close();
  await sleep(600);

  // Lobby on a TV, captured as players join: lobby-0..3.jpg (for the video) and lobby.png (all four).
  const tv = await hideDemo(await maskContext(await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1, colorScheme: 'dark', reducedMotion: 'reduce' })));
  const tp = await tv.newPage();
  await tp.goto(`${base}/lobby`);
  await settle(tp);
  await sleep(1500);
  const shootLobby = async (n) => {
    await hideDemoBanner(tp);
    await maskPage(tp);
    const file = n < 4 ? `lobby-${n}.jpg` : 'lobby.png';
    await tp.screenshot(n < 4 ? { path: join(outDir, file), type: 'jpeg', quality: 88 } : { path: join(outDir, file) });
    console.log(`[capture] ${file}`);
  };
  await shootLobby(0);
  const extras = [];
  for (let i = 1; i <= 4; i++) {
    const ctx = await phone({ width: 844, height: 390 });
    const p = await ctx.newPage();
    await p.goto(`${base}/`);
    extras.push(ctx);
    await sleep(2200);
    await shootLobby(i);
  }

  for (const c of extras) await c.close();
} finally {
  await browser.close();
  stop();
}
console.log(`[capture] done -> ${outDir}`);
