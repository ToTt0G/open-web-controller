"""Command line entry point: `owc` / `python app.py` / `python -m owc`."""

from __future__ import annotations

import argparse
import atexit
import errno
import logging
import os
import signal
import ssl
import sys
import threading
import webbrowser

from . import __version__
from .backends import CHOICES, EVDEV_INSTALL_HINT, PAD_TYPES, BackendError, create_backend
from .net import TLS_MODES, get_local_ip, get_mkcert_ca_path, plan_tls

VIGEM_URL = "https://github.com/nefarius/ViGEmBus/releases/latest"
PYTHON_URL = "https://www.python.org/downloads/"
UDEV_HELP = """\
  Linux needs write access to /dev/uinput for a real gamepad. One-time fix:
      sudo modprobe uinput
      echo uinput | sudo tee /etc/modules-load.d/uinput.conf
      echo 'KERNEL=="uinput", SUBSYSTEM=="misc", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"' \\
          | sudo tee /etc/udev/rules.d/99-open-web-controller.rules
      sudo usermod -aG input "$USER"
      sudo udevadm control --reload-rules && sudo udevadm trigger
  Then log out and back in (group change) and restart Open Web Controller.
  Also make sure python-evdev is installed. """ + EVDEV_INSTALL_HINT
VIGEM_HELP = f"""\
  Windows needs the ViGEmBus driver for a real Xbox controller:
      1. Download and install ViGEmBus: {VIGEM_URL}
      2. Restart Open Web Controller (reboot if it still fails)."""


def _utf8_console() -> None:
    """Avoid UnicodeEncodeError on Windows cp1252 consoles; line-buffer so the banner reaches logs/pipes."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError, OSError):
            pass
    if os.name == "nt":
        try:  # enable ANSI/VT processing so the QR code and colors render
            import ctypes

            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
        except Exception:
            pass


def data_dir() -> str:
    """Writable folder for certs and first-run markers."""
    env = os.environ.get("OWC_HOME")
    if env:
        return env
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(repo, "app.py")) and os.access(repo, os.W_OK):
        return repo  # source checkout: keep the historical ./certs location
    return os.path.join(os.path.expanduser("~"), ".open-web-controller")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _int_range(lo: int, hi: int, env: str | None = None):
    also = f" (check {env} too)" if env else ""

    def parse(v: str) -> int:
        try:
            n = int(v)
        except ValueError:
            raise argparse.ArgumentTypeError(f"expected a whole number {lo}..{hi}, got {v!r}{also}") from None
        if not lo <= n <= hi:
            raise argparse.ArgumentTypeError(f"expected {lo}..{hi}, got {n}{also}")
        return n

    return parse


def _choice(options, env: str):
    def parse(v: str) -> str:
        v = v.strip().lower()
        if v not in options:
            raise argparse.ArgumentTypeError(f"{v!r} is not one of {', '.join(options)} (check {env} too)")
        return v

    return parse


def _env_str(name: str) -> str | None:
    """Env default handed to argparse as a string, so the option's `type` check runs on it too
    (argparse runs `type` on string defaults, but never checks `choices` on a default)."""
    v = os.environ.get(name, "").strip()
    return v or None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="owc",
        description="Open Web Controller - use phones as virtual Xbox controllers.",
        epilog="More env vars: OWC_PUBLIC_HOST (hostname for --tls custom, e.g. a Tailscale name), "
               "OWC_HOME (where certs and settings are kept). Troubleshooting (firewall, DNS rebinding, "
               "drivers): https://github.com/ToTt0G/open-web-controller#troubleshooting",
    )
    p.add_argument("--host", default=os.environ.get("OWC_HOST", "0.0.0.0"),
                   help="interface to bind (default 0.0.0.0, env OWC_HOST)")
    p.add_argument("--port", type=int, default=_env_int("OWC_PORT", 5000),
                   help="port (default 5000, env OWC_PORT); the next free port is used if busy")
    p.add_argument("--backend", choices=CHOICES, default=os.environ.get("OWC_BACKEND", "auto").lower(),
                   help="virtual gamepad driver (default auto, env OWC_BACKEND)")
    p.add_argument("--max-players", type=_int_range(1, 8, "OWC_MAX_PLAYERS"),
                   default=_env_str("OWC_MAX_PLAYERS") or "8",
                   help="phone player slots, 1-8 (default 8, env OWC_MAX_PLAYERS)")
    p.add_argument("--pad-type", type=_choice(PAD_TYPES, "OWC_PAD_TYPE"), metavar="{" + ",".join(PAD_TYPES) + "}",
                   default=_env_str("OWC_PAD_TYPE") or "auto",
                   help="Windows virtual pad: auto (default) = Xbox 360 while XInput has a free slot (4 in "
                        "total incl. real pads), then DualShock 4; xbox / ds4 force one type. env OWC_PAD_TYPE")
    p.add_argument("--pc-controllers", type=_int_range(0, 8, "OWC_PC_CONTROLLERS"),
                   default=_env_str("OWC_PC_CONTROLLERS"),
                   help="number of controllers plugged into this PC, 0-8 (default: detected; "
                        "env OWC_PC_CONTROLLERS)")
    p.add_argument("--tls", choices=TLS_MODES, default=os.environ.get("OWC_TLS", "auto").lower(),
                   help="auto (default): trusted HTTPS via *.local-ip.sh, no cert install, falls back to "
                        "plain HTTP; http; selfsigned (mkcert if installed); custom (--cert/--key). env OWC_TLS")
    p.add_argument("--no-https", dest="tls", action="store_const", const="http", help="alias for --tls http")
    p.add_argument("--cert", default=os.environ.get("OWC_CERT"), help="certificate PEM for --tls custom")
    p.add_argument("--key", default=os.environ.get("OWC_KEY"), help="private key PEM for --tls custom")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--open", dest="open", action="store_true", default=None,
                   help="open the lobby in the default browser (default when run interactively)")
    g.add_argument("--no-open", dest="open", action="store_false", help="do not open a browser")
    p.add_argument("--no-qr", action="store_true", help="do not print the terminal QR code")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="more detail: demo backend logs button changes, plus debug logging")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def _print_qr(url: str) -> None:
    try:
        import qrcode

        qr = qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.make(fit=True)
        import io

        buf = io.StringIO()
        qr.print_ascii(out=buf, invert=True)
        print("\n".join("    " + line for line in buf.getvalue().splitlines()))
    except Exception:
        pass


def _firewall_hint(port: int, home: str, fallback_port: int | None = None) -> None:
    if os.name != "nt":
        return
    marker = os.path.join(home, ".firewall-hint-shown")
    if os.path.exists(marker):
        return
    print("  Windows Firewall: if phones can't connect, allow the port once (Admin terminal):")
    print(f'      netsh advfirewall firewall add rule name="Open Web Controller" dir=in '
          f"action=allow protocol=TCP localport={port}" + (f",{fallback_port}" if fallback_port else ""))
    print("     (or click 'Allow access' on the Windows Defender Firewall prompt, Private networks)\n")
    try:
        os.makedirs(home, exist_ok=True)
        open(marker, "w").close()
    except OSError:
        pass


class werkzeug_quiet:
    """Silence werkzeug's 'Address already in use' banner while probing ports."""

    def __enter__(self):
        import io

        self._err = sys.stderr
        sys.stderr = io.StringIO()

    def __exit__(self, *exc):
        sys.stderr = self._err
        return False


# "port taken / not allowed" -> try the next port. Anything else (bad --host, TLS) is re-raised.
PORT_BUSY_ERRNOS = {errno.EADDRINUSE, errno.EACCES, 10048, 10013}  # + WSAEADDRINUSE, WSAEACCES


def bind_port_pair(app, host: str, port: int, ssl_context=None, pair: bool = False, attempts: int = 20,
                   make=None):
    """Bind the main server (and, with `pair`, the plain-HTTP fallback on port+1) BEFORE anything
    is advertised. Retries the next pair only when a port is busy (EADDRINUSE/EACCES, or a bare
    SystemExit from werkzeug); other errors (e.g. ssl.SSLError, unknown --host) propagate.
    Returns (port, main_server, fallback_server|None) or None.
    """
    from .server import make_wsgi_server

    make = make or make_wsgi_server
    for _ in range(attempts):
        if port > 65534:
            return None
        main_srv = fb_srv = None
        try:
            main_srv = make(app, host, port, ssl_context)
            if pair:
                fb_srv = make(app, host, port + 1, None)
            return port, main_srv, fb_srv
        except (OSError, SystemExit) as e:
            for srv in (main_srv, fb_srv):
                if srv is not None:
                    try:
                        srv.server_close()
                    except Exception:
                        pass
            if isinstance(e, OSError) and getattr(e, "errno", None) not in PORT_BUSY_ERRNOS:
                raise
            port += 2 if pair else 1
    return None


def _start_http_fallback(srv) -> None:
    """Serve the same app (incl. Socket.IO) over plain HTTP on the already-bound fallback server."""

    def run():
        try:
            srv.serve_forever()
        except (Exception, SystemExit) as e:  # never take the main server down with it
            print(f"  Note: HTTP fallback stopped ({e}).")

    threading.Thread(target=run, name="owc-http-fallback", daemon=True).start()


def main(argv=None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("werkzeug").setLevel(logging.INFO if args.verbose else logging.ERROR)
    for noisy in ("engineio", "socketio", "engineio.server", "socketio.server"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if not args.verbose:
        logging.getLogger("owc.backend").setLevel(logging.WARNING)

    bar = "=" * 60
    print(bar)
    print(f"  Open Web Controller v{__version__}  -  Every phone is a controller.")
    print(bar)

    # ---- backend
    try:
        backend, warning = create_backend(args.backend, args.pad_type)
    except BackendError as e:
        print(f"\n  ERROR: {e}")
        if args.backend == "vigem":
            print(VIGEM_HELP)
        elif args.backend == "uinput":
            print(UDEV_HELP)
        print("  Tip: run with --backend demo to try the UI without a driver.")
        return 2
    print(f"\n  Gamepad backend: {backend.name} - {backend.description}")
    if warning:
        print(f"\n  WARNING: {warning}")
        if sys.platform == "win32":
            print(VIGEM_HELP)
        elif sys.platform.startswith("linux"):
            print(UDEV_HELP)
        print()

    # ---- TLS (decided first: HTTPS needs two ports, <port> https + <port+1> http fallback)
    if args.cert and args.key and args.tls == "auto":
        args.tls = "custom"
    ip = get_local_ip()
    home = data_dir()
    if args.tls != "http":
        print("  Checking the trusted HTTPS link (up to 5 seconds)...")
    tls = plan_tls(args.tls, os.path.join(home, "certs"), ip, cert=args.cert, key=args.key)
    for w in tls.warnings:
        print(f"  Note: {w}.")
        print("  Phones will use plain HTTP: everything works except install-as-app and gyro aim.")
        if args.tls == "custom":
            print("  Fix: pass the certificate (fullchain) with --cert and its private key with --key.")
        elif args.tls != "selfsigned":
            print('  Fix: see "DNS rebinding protection" in the README troubleshooting section.')

    # ---- app + ports (both ports of an HTTPS pair are bound before any URL is advertised)
    from .server import create_app, serve  # after logging setup

    app, socketio = create_app(backend, port=args.port, https=tls.https, public_ip=ip, tls_mode=tls.mode,
                               max_players=args.max_players, pc_controllers=args.pc_controllers)
    ssl_ctx = tls.ssl_context
    bound = None
    try:
        with werkzeug_quiet():
            bound = bind_port_pair(app, args.host, args.port, ssl_ctx, pair=tls.https)
    except OSError as e:  # not a busy port: bad certificate, unknown --host, ...
        kind = "the TLS certificate/key could not be loaded" if isinstance(e, ssl.SSLError) else \
            f"could not listen on {args.host}:{args.port}"
        print(f"\n  ERROR: {kind}: {e}")
        return 2
    if bound is None:
        print(f"\n  ERROR: no free port found near {args.port}. Pick one with --port.")
        return 2
    port, main_srv, fb_srv = bound
    if port != args.port:
        print(f"  Port {args.port} is busy -> using port {port} instead.")
    join_url, fallback_url = tls.urls(ip, port)
    app.config["OWC"].update(port=port, join_url=join_url, fallback_url=fallback_url)
    hub = app.extensions["owc_hub"]

    def cleanup():
        hub.close_all()

    atexit.register(cleanup)

    def on_signal(sig, _frame):
        print("\n  Shutting down... releasing virtual controllers.", flush=True)
        cleanup()
        os._exit(0)

    signal.signal(signal.SIGINT, on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, on_signal)

    # ---- banner
    mode_text = {
        "trusted": "secure HTTPS, no certificate install needed",
        "http": "plain HTTP (works everywhere; install-as-app/gyro need HTTPS)",
        "selfsigned": "self-signed HTTPS (phones show a warning unless mkcert's CA is installed)",
        "custom": "HTTPS with your certificate",
    }[tls.mode]
    print(f"  Connection: {mode_text}")
    print("\n  " + "-" * 56)
    print(f"  Phones (scan or type):  {join_url}")
    if fallback_url:
        print(f"  Not loading? Try:       {fallback_url}")
    print(f"  TV / PC (lobby):        {join_url}/lobby")
    print("  " + "-" * 56)
    if not args.no_qr:
        print("\n  Scan with your phone camera (same Wi-Fi):")
        _print_qr(join_url)
    if tls.mode == "selfsigned" and get_mkcert_ca_path() is None:
        print("  Phones will show a certificate warning the first time - tap 'Advanced' -> 'Proceed'.")
    if ip.startswith("127."):
        print("  WARNING: no LAN address found - phones can't connect. Check your Wi-Fi/Ethernet.")
    _firewall_hint(port, home, fb_srv.server_address[1] if fb_srv is not None else None)

    open_browser = args.open if args.open is not None else (sys.stdin.isatty() and sys.stdout.isatty())
    if open_browser:
        lobby = f"{join_url}/lobby"
        threading.Timer(1.2, lambda: webbrowser.open(lobby)).start()
        print(f"  Opening the lobby in your browser ({lobby})")
    print("\n  Press Ctrl+C to stop.\n", flush=True)

    if fb_srv is not None:
        _start_http_fallback(fb_srv)

    try:
        serve(app, socketio, server=main_srv)
    except OSError as e:
        print(f"\n  ERROR: could not start the server on port {port}: {e}")
        return 1
    finally:
        cleanup()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
