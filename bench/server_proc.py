"""Benchmark server: the real OWC app + a timestamping "bench" backend.

Run by bench.run in its own process (so server and simulated phones never share a GIL):

    python -m bench.server_proc --port 5600 [--tls http|selfsigned]

Every simulated phone puts `_t` (time.perf_counter_ns() at send time) into its
`input` payloads. The real server ignores unknown keys; here we wrap
owc.server.sanitize_input to remember `_t` in a thread-local, and the bench pad
records `apply_time - _t` when the virtual pad is actually updated. On Linux
perf_counter_ns is CLOCK_MONOTONIC, shared by all processes on the host, so the
latency is a true cross-process client-send -> backend-apply measurement.

GET /_bench/stats?from=&to= returns {received, applied, lat_ns} for inputs sent in [from, to) and resets.
"""

from __future__ import annotations

import argparse
import logging
import os
import tempfile
import threading
import time

import owc.server as srv
from owc.backends import Backend, DemoPad

_tl = threading.local()
_stats_lock = threading.Lock()
_stats = {"recv": [], "lat": []}  # recv: send stamps; lat: (send stamp, latency)


def _wrap_sanitize(orig):
    def sanitize_input(data):
        if isinstance(data, dict) and "_t" in data:
            _tl.t = data["_t"]
            _stats["recv"].append(data["_t"])
        return orig(data)

    return sanitize_input


class BenchPad(DemoPad):
    def apply(self, state):
        now = time.perf_counter_ns()
        super().apply(state)
        t = getattr(_tl, "t", None)
        if t is not None:
            _tl.t = None
            _stats["lat"].append((t, now - t))


class BenchBackend(Backend):
    name = "bench"
    description = "benchmark backend (timestamps every applied input)"

    def open(self, slot, on_rumble=None):
        return BenchPad(slot)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5600)
    ap.add_argument("--tls", choices=("http", "selfsigned"), default="http")
    args = ap.parse_args(argv)

    # Same logging setup as owc.cli (non-verbose).
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    for noisy in ("werkzeug", "engineio", "socketio", "engineio.server", "socketio.server", "owc.backend"):
        logging.getLogger(noisy).setLevel(logging.WARNING if noisy != "werkzeug" else logging.ERROR)
    logging.getLogger("owc").setLevel(logging.WARNING)

    srv.sanitize_input = _wrap_sanitize(srv.sanitize_input)
    orig_apply = srv.ControllerHub.apply_input

    def apply_input(self, sid, clean):  # clear the stamp even if the hub skipped an unchanged state
        try:
            return orig_apply(self, sid, clean)
        finally:
            _tl.t = None

    srv.ControllerHub.apply_input = apply_input
    app, socketio = srv.create_app(BenchBackend(), port=args.port, https=args.tls != "http",
                                   public_ip="127.0.0.1")

    @app.route("/_bench/stats")
    def bench_stats():
        from flask import jsonify, request

        t0 = int(request.args.get("from", 0))
        t1 = int(request.args.get("to", 2**63))
        with _stats_lock:
            recv, lat = _stats["recv"], _stats["lat"]
            _stats["recv"], _stats["lat"] = [], []
        lat_ns = [d for t, d in lat if t0 <= t < t1]
        received = sum(1 for t in recv if isinstance(t, int) and t0 <= t < t1)
        return jsonify({"received": received, "applied": len(lat_ns), "lat_ns": lat_ns})

    ssl_ctx = None
    if args.tls == "selfsigned":
        from owc.net import _self_signed

        d = tempfile.mkdtemp(prefix="owc-bench-")
        cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
        _self_signed(cert, key, "127.0.0.1")
        ssl_ctx = (cert, key)

    serve = getattr(srv, "serve", None)
    if serve is not None:  # the production entry point (owc.cli uses the same function)
        kw = {}
        if os.environ.get("BENCH_SWITCH") is not None:  # A/B the GIL switch interval (0 = CPython default)
            kw["switch_interval"] = float(os.environ["BENCH_SWITCH"])
        serve(app, socketio, host=args.host, port=args.port, ssl_context=ssl_ctx, **kw)
    else:
        kw = {"host": args.host, "port": args.port, "allow_unsafe_werkzeug": True,
              "use_reloader": False, "log_output": False}
        if ssl_ctx:
            kw["ssl_context"] = ssl_ctx
        socketio.run(app, **kw)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
