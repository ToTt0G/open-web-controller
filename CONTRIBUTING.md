# Contributing to Open Web Controller

Thanks for wanting to help. Bug reports, docs fixes, UI polish and new backends are all welcome. This page gets you from clone to pull request.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Quick dev setup

You need Python 3.9 or newer. You do **not** need ViGEmBus or `/dev/uinput`: the demo backend runs everywhere, including macOS and CI.

```bash
git clone https://github.com/ToTt0G/open-web-controller.git
cd open-web-controller
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
```

Run the server with the demo backend:

```bash
python app.py --backend demo -v
```

The lobby opens in your browser. Open the controller URL in a second tab (or on your phone) and press things: the lobby cards react. With `-v` the console also prints every button change, for example `[demo] pad 1 buttons: a,lb`. Sticks and triggers are not logged, watch them in the lobby. No driver, no game needed.

Handy flags while developing:

| Flag | Why |
| --- | --- |
| `--backend demo` | No virtual gamepad driver needed |
| `-v` | Demo backend logs pads opening and closing and every button change. Without it you only see phones joining and leaving |
| `--tls http` | Plain HTTP, no certificate download, nothing to trust |
| `--no-open` | Don't pop a browser tab on every restart |
| `--port 5050` | Run next to another instance |
| `--pc-controllers 3` | Pretend three controllers are plugged into the PC, to see how the lobby numbers phones after them |

Run `python app.py --help` for the full list.

## Tests and linting

```bash
pytest          # unit and protocol tests, run against the demo backend
ruff check .    # lint
```

Both run in CI on Windows and Linux for every pull request. Please add or update a test when you change server behavior, especially input validation: a malformed message from a phone must never crash the server.

## Project layout

```text
app.py                  Thin launcher, kept so `python app.py` works
owc/                    The server package (also installed as the `owc` command)
  cli.py                Command-line flags and the startup banner
  server.py             Flask routes and Socket.IO event handlers
  backends.py           Virtual gamepad backends: vigem, uinput, demo
  net.py                LAN address detection, ports, certificates
templates/              Controller, lobby, setup and offline pages
static/                 CSS, JS, icons, fonts, PWA manifest, service worker
tests/                  pytest suite
scripts/                One-click launchers (start-windows.bat, start.sh)
promo/                  Remotion project that renders the demo video
docs/                   Brand guide, protocol reference, README media
```

## Working on the UI

- Use the demo backend and a desktop browser for fast iteration. The controller also accepts keyboard input on desktop, see "Controls" in the README.
- Test on a real phone before you open the pull request. Touch behavior, safe areas and browser quirks do not show up in desktop emulation. Android Chrome and iOS Safari are the two that matter.
- Follow [docs/brand.md](docs/brand.md) for colours, type and voice. Short version: graphite surfaces, the player colour is the only light, sentence case, no exclamation marks.
- Fonts and Socket.IO are vendored in `static/vendor/` so the controller works without internet. Please don't add CDN links.
- Bump the cache version in `static/sw.js` when you change cached assets, or installed PWAs keep serving the old files.

## Working on the server or a backend

- The message format between phone and server is documented in [docs/protocol.md](docs/protocol.md). If you change it, update that file, the README and the CHANGELOG in the same pull request.
- A backend turns a normalized pad state (buttons, two sticks, two triggers) into a virtual device. Look at `DemoBackend` in `owc/backends.py` for the smallest possible example. Driver modules must be imported lazily so the app still starts on machines without them.
- Test real backends against something that shows raw input before you test a game: `joy.cpl` on Windows, `evtest` on Linux, or <https://hardwaretester.com/gamepad> in a browser.

## Re-rendering the promo video

The demo video and GIF in the README are generated from code in `promo/` with [Remotion](https://www.remotion.dev/). You only need this if you change the UI enough that the video looks out of date. It requires Node.js 20+ and ffmpeg, details are in [promo/README.md](promo/README.md).

```bash
cd promo
npm ci
npm run studio      # preview and edit scenes interactively
npm run build:all   # capture fresh UI screenshots, then render everything
```

`npm run render` re-renders without recapturing screenshots. Output goes to `docs/media/demo.mp4`, `docs/media/demo.gif` and `docs/media/demo-poster.png`. Commit the new files together with the change that made them necessary.

The GitHub social card is plain HTML: edit `docs/media/social-preview.html` and re-render it with the command in the comment at the top of that file.

## Pull requests

1. Open an issue first for anything larger than a small fix, so nobody builds the same thing twice.
2. Branch from `main`. Keep a pull request to one topic.
3. Make sure `pytest` and `ruff check .` pass.
4. Add a line to `CHANGELOG.md` under "Unreleased" for anything a user would notice.
5. For UI changes, include before and after screenshots at the same viewport.
6. Say how you tested it: which backend, which phone, which browser.

## Reporting bugs and asking for features

Use the [issue templates](https://github.com/ToTt0G/open-web-controller/issues/new/choose). For bugs, the console output and the backend name (shown in the startup banner and at `/status`) save a lot of back and forth. For anything security related, see [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
