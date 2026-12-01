# Promo video

A ~37 s, 1920x1080, 30 fps showcase for Open Web Controller, built with
[Remotion](https://www.remotion.dev/) 4 (pinned) and real 3D via `@remotion/three` +
`@react-three/fiber` + `@react-three/drei`. Colours, fonts and motion follow
[`docs/brand.md`](../docs/brand.md). The fonts are copied from `static/vendor/fonts/`.

Outputs (committed, linked from the README):

| File | What |
| --- | --- |
| `docs/media/demo.mp4` | full video, H.264 yuv420p + original soundtrack (AAC 192k, 48 kHz stereo), `+faststart`, < 15 MB |
| `docs/media/demo.gif` | silent 7.4 s looping highlight ("Scan. Sit. Play."), 960 px, ffmpeg palettegen, < 8 MB |
| `docs/media/demo-poster.png` | end-card frame, use as the `<video poster>` |

## Rebuild everything

Requires Node 20+, ffmpeg, Python with the app's requirements (a `.venv` next to or above the
repo is picked up automatically, or set `OWC_PYTHON`), and a Chromium from
`npx playwright install chromium` (or set `CHROMIUM_PATH`).

```bash
cd promo
npm ci
npm run build:all   # recapture UI screenshots + render mp4, gif and poster
```

Steps on their own:

```bash
npm run capture     # start app.py --backend demo --no-https on :5088, write public/shots/*.png
npm run audio       # rebuild the soundtrack, public/audio/promo-mix.m4a (about 25 s)
npm run audio:mux   # same, then swap it into the existing docs/media/demo.mp4 (no frame re-render)
npm run render      # bundle once, render out/promo-master.mp4, encode docs/media/demo.*
npm run render:gif  # re-cut only the gif from out/promo-master.mp4
npm run studio      # live preview in Remotion Studio
```

A full render takes about 22 minutes on 8 CPU cores with software WebGL (`swangle`; R3F draws a
frame in ~20 ms, the time goes into compositing the WebGL canvas in software). More tabs do not
help on CPU and can crash a tab; `REMOTION_CONCURRENCY` (default 3) sets them. With a GPU, try
`REMOTION_GL=angle npm run render`. The bundle is written to `out/.bundle-*` and removed after the
render; `out/promo-master.mp4` (git-ignored) is kept so `npm run render:gif` can re-cut the gif.

## Soundtrack

Music and sound effects are synthesised from scratch by [`audio/generate.py`](audio/generate.py)
(numpy + scipy: band-limited oscillators, supersaw pads, FM bells, drums from noise and pitched
sines, a synthetic-impulse reverb). It uses no samples and no downloaded audio, so the soundtrack
is original and covered by the repo's MIT licence. The script is deterministic (seeded noise), so
every run produces the same file.

- **Timing.** [`src/timings.json`](src/timings.json) is the single source of timing for both the
  composition and the soundtrack. Change an event there and both follow; then run
  `npm run audio` (and `npm run render` for new frames).
- **Music.** 123.7 BPM with the title card as beat 0. At this tempo the certificate-shatter hero
  beat lands on beat 39 and the end card on beat 58, so the drops hit those moments. The track is
  a future-garage / synthwave bed in A minor:
  - Intro: filtered pad.
  - Title: impact and a half-time groove.
  - "Scan. Sit. Play." and features: four-on-the-floor with a sidechain pump.
  - Cert warning: a tension roll.
  - Hero: full drop with a bell hook.
  - End card: a Cmaj9 bloom that fades out.
- **SFX.** Each effect is placed on its on-screen event:
  - whooshes on camera moves
  - screen-on flicker ticks
  - QR scanner sweep and lock chime
  - "Scan / Sit / Play" stamps and one pitched pop per player (the E-G-B-D player motif, also
    played by the ring at the title)
  - taps
  - a vibration-motor buzz on the rumble beat
  - a warning blip, marker zip and glass shatter for the certificate dialog
  - an "app lands" thunk and chime
  - typing ticks, one per frame the URL grows
  - logo shimmers and the "Star it" pop
- **Mix.** The music stem is about -16.8 LUFS and the SFX stem about -20.8 LUFS as mixed. The
  final mix is -16 LUFS integrated with a true peak of -1.2 dBTP after AAC encoding (measured
  with ffmpeg `ebur128`). The generator band-limits to 17.5 kHz, applies a lookahead true-peak
  limiter (4x oversampled), re-encodes and lowers its ceiling until the encoded file is ≤ -1 dBTP.
- **Checks.** Every run prints per-scene short-term loudness. It writes stems, the mix WAV and a
  waveform and spectrogram to `out/audio/` (git-ignored) for inspection.
- **Python.** `npm run audio` uses `OWC_PYTHON`, else a `.venv` next to or above the repo, else
  `python3`. Dependencies are in `audio/requirements.txt`.

`src/Promo.tsx` plays `public/audio/promo-mix.m4a` through `<Audio>`, so Studio previews and
renders include it. `scripts/render.mjs` copies that AAC stream into `docs/media/demo.mp4`
unchanged, so there is no second lossy encode.

## Screenshots

`capture-shots.mjs` drives the real UI with Playwright:

| File | Viewport |
| --- | --- |
| `controller-landscape.png` | 844x390 @3x, Player 1, first-run tips dismissed |
| `controller-portrait.png` | 390x844 @3x |
| `settings.png` | 844x390 @3x, settings sheet open |
| `lobby-0.jpg` … `lobby-3.jpg`, `lobby.png` | 1920x1080, the TV lobby as players 0-4 join |

The capture rewrites the machine's LAN address to `192.168.1.42` (in text and in the lobby's QR
codes) so screenshots never publish your network details. Set `OWC_MASK_IP=0` to turn that off.
The "Demo mode" notice is hidden because the capture runs the demo backend. Use `OWC_URL` to
capture an already running server instead of starting one.

## Storyboard

| Time | Beat |
| --- | --- |
| 0-3.7 s | Cold open: a phone drifts out of the dark, screen flickers on. "No spare controllers? Grab a phone." |
| 3.5-7.2 s | Title: the quadrant ring draws in player order, spins once and settles; wordmark; "Every phone is a controller." |
| 7.1-14.6 s | Scan. Sit. Play.: TV lobby, a phone scans the QR, rotates to landscape and takes slot 1; players 2-4 fly in and the TV fills up |
| 14.4-17.5 s | Full Xbox layout with touch ripples |
| 17.5-21.2 s | Rumble (phone shakes), then gyro aim (phone tilts, crosshair follows) |
| 21-26.3 s | Hero: a certificate warning is struck out and shatters; the app icon drops onto a phone home screen; trusted `local-ip.sh` HTTPS link types in. "Install it like an app. Zero certificates." |
| 26.2-29 s | Windows + Linux (ViGEmBus / uinput) |
| 28.9-31.8 s | Latency: live round-trip pill and graph (illustrative values) |
| 31.7-37.3 s | End card: ring, wordmark, tagline, chips, repo URL, "Star it" |

Scene timing lives in `src/Promo.tsx`; each scene is in `src/scenes/`. Everything is driven by
`useCurrentFrame()` (no clocks, no `Math.random`), so renders are deterministic.
