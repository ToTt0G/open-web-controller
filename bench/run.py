"""Open Web Controller latency / scalability benchmark.

    python -m bench.run --clients 1,4,16,64 --seconds 10 --label baseline

For every N it starts a fresh server process (bench.server_proc: the real app with a
timestamping backend), N simulated phones spread over several client processes
(python-socketio asyncio client, real WebSocket transport), and one lobby screen in
its own process. Each phone sends a realistic stream:

* stick moves at --rate Hz (default 60; circle + noise so values always change),
* a button press/release burst every ~250 ms (A, then B, held ~80 ms),
* a right-trigger slide (10 steps) every ~2 s,
* one `ping` with ack per second (RTT).
* with --batch, all analog changes of a frame go out as ONE {type:'batch', inputs:[...]} emit.

Phone #0 additionally sends left-trigger "probe" values that the lobby matches to
measure lobby echo latency (phone send -> lobby receives controller_input).

Metrics per N (measurement window excludes --warmup):
  apply latency  client emit -> backend pad.apply (shared CLOCK_MONOTONIC)
  ping RTT       sio.call('ping') round trip
  lobby echo     probe emit -> lobby receives controller_input
  throughput     inputs applied per second
  dropped        sent but never received by the server; coalesced: received but not applied
  CPU            server process CPU % (100 = one core)

Results: bench/results/<label>.json (summaries + 200-point quantile sketches; --raw adds all samples).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing as mp
import os
import platform
import random
import socket
import subprocess
import sys
import time
import urllib.request

pc = time.perf_counter_ns
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "bench", "results")


# ------------------------------------------------------------------ stats helpers
def pct(sorted_vals, p):
    if not sorted_vals:
        return None
    k = min(len(sorted_vals) - 1, max(0, int(math.ceil(p / 100 * len(sorted_vals))) - 1))
    return sorted_vals[k]


def summarize_ms(vals_ns):
    v = sorted(x / 1e6 for x in vals_ns)
    if not v:
        return {"n": 0}
    return {"n": len(v), "p50": round(pct(v, 50), 3), "p95": round(pct(v, 95), 3),
            "p99": round(pct(v, 99), 3), "max": round(v[-1], 3), "mean": round(sum(v) / len(v), 3)}


def sketch_ms(vals_ns, points=200):
    v = sorted(x / 1e6 for x in vals_ns)
    if not v:
        return []
    return [round(v[min(len(v) - 1, int(i * len(v) / points))], 3) for i in range(points)] + [round(v[-1], 3)]


# ------------------------------------------------------------------ client processes
def _ssl_kw():
    return {"ssl_verify": False}


async def _phone(idx, url, rate, t_start, t_win0, t_win1, out, probe_log, batch=False):
    import socketio

    sio = socketio.AsyncClient(reconnection=False, **_ssl_kw())
    await sio.connect(url, transports=["websocket"], wait_timeout=15)
    rng = random.Random(idx)
    period = 1e9 / rate
    sent = 0
    rtts = []

    async def pinger():
        await asyncio.sleep(max(0, (t_start - pc()) / 1e9) + rng.random())
        while pc() < t_win1:
            t0 = pc()
            try:
                await sio.call("ping", timeout=5)
                if t_win0 <= t0 < t_win1:
                    rtts.append(pc() - t0)
            except Exception:
                rtts.append(5e9)
            await asyncio.sleep(1.0)

    ptask = asyncio.create_task(pinger())
    # phase offset so phones are not lock-stepped
    await asyncio.sleep(max(0, (t_start - pc()) / 1e9) + rng.random() * period / 1e9)
    tick = 0
    next_t = pc()
    phase = rng.random() * 6.28
    btn_every = max(1, int(rate * 0.25))
    trig_every = max(1, int(rate * 2.0))
    probe_seq = 0
    while True:
        now = pc()
        if now >= t_win1:
            break
        a = phase + tick * 0.05
        msgs = [{"type": "stick", "stick": "left" if tick % 2 else "right",
                 "x": round(0.8 * math.cos(a) + rng.uniform(-0.02, 0.02), 4),
                 "y": round(0.8 * math.sin(a) + rng.uniform(-0.02, 0.02), 4)}]
        b = tick % btn_every
        if b == 0:
            msgs.append({"type": "button", "button": "a", "pressed": True})
        elif b == max(1, int(rate * 0.08)):
            msgs.append({"type": "button", "button": "a", "pressed": False})
        if b == 1:
            msgs.append({"type": "button", "button": "b", "pressed": True})
        elif b == max(2, int(rate * 0.08) + 1):
            msgs.append({"type": "button", "button": "b", "pressed": False})
        tr = tick % trig_every
        if tr < 10:
            msgs.append({"type": "trigger", "trigger": "right", "value": tr / 9})
        if probe_log is not None and tick % 3 == 0:
            probe_seq += 1
            v = (probe_seq % 997 + 1) / 1000
            msgs.append({"type": "trigger", "trigger": "left", "value": v})
        if batch:  # one combined emit per frame for all analog controls; buttons stay separate
            analog = [m for m in msgs if m["type"] != "button"]
            msgs = [m for m in msgs if m["type"] == "button"]
            if analog:
                msgs.append({"type": "batch", "inputs": analog})
        for m in msgs:
            t = pc()
            m["_t"] = t
            for sub in m.get("inputs", (m,)):
                if probe_log is not None and sub.get("trigger") == "left":
                    probe_log[sub["value"]] = t
            await sio.emit("input", m)
            # Count by this message's own stamp, the same rule the server uses for "received";
            # judging by the tick start miscounted the last message of a tick straddling the edge.
            if t_win0 <= t < t_win1:
                sent += 1
        tick += 1
        next_t += period
        delay = (next_t - pc()) / 1e9
        if delay > 0:
            await asyncio.sleep(delay)
        else:
            next_t = pc()  # we are late; don't burst to catch up
            await asyncio.sleep(0)
    await ptask
    out["sent"] += sent
    out["rtt"].extend(rtts)
    await sio.disconnect()


def phone_worker(ids, url, rate, t_start, t_win0, t_win1, q, probe_dict, batch=False):
    async def main():
        out = {"sent": 0, "rtt": [], "errors": 0}
        tasks = []
        for i in ids:
            tasks.append(asyncio.create_task(_phone(i, url, rate, t_start, t_win0, t_win1, out,
                                                    probe_dict if i == 0 else None, batch)))
            await asyncio.sleep(0.01)  # stagger connects
        res = await asyncio.gather(*tasks, return_exceptions=True)
        out["errors"] = sum(1 for r in res if isinstance(r, BaseException))
        out["error_samples"] = [repr(r) for r in res if isinstance(r, BaseException)][:3]
        return out

    t0 = time.process_time()
    out = asyncio.run(main())
    out["cpu_s"] = time.process_time() - t0
    if probe_dict is not None:
        out["probe"] = dict(probe_dict)
    q.put(("phones", out))


def lobby_worker(url, t_win0, t_win1, q, probe_q_ready):
    """Lobby screen: counts echoes and records probe arrival times."""

    async def main():
        import socketio

        sio = socketio.AsyncClient(reconnection=False, **_ssl_kw())
        arrivals = []  # (value, t)
        count = [0]

        @sio.on("controller_input")
        async def on_input(data):
            t = pc()
            if t_win0 <= t < t_win1 + 1e9:
                count[0] += 1
            inp = data.get("input", {}) if isinstance(data, dict) else {}
            if inp.get("type") == "trigger" and inp.get("trigger") == "left":
                arrivals.append((inp.get("value"), t))

        await sio.connect(url + "?type=lobby", transports=["websocket"], wait_timeout=15)
        await sio.emit("join_lobby")
        probe_q_ready.set()
        await asyncio.sleep(max(0, (t_win1 - pc()) / 1e9) + 1.0)
        await sio.disconnect()
        return {"echoes": count[0], "arrivals": arrivals}

    t0 = time.process_time()
    out = asyncio.run(main())
    out["cpu_s"] = time.process_time() - t0
    q.put(("lobby", out))


# ------------------------------------------------------------------ server process
def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(port, tls, extra_env=None):
    env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    env.update(extra_env or {})
    cmd = [sys.executable, "-m", "bench.server_proc", "--port", str(port), "--tls", tls]
    if os.environ.get("BENCH_PYSPY"):  # e.g. BENCH_PYSPY=/tmp/prof.txt -> py-spy raw flamegraph of the server
        cmd = ["py-spy", "record", "--gil", "-r", "250", "-f", "raw", "-o", os.environ["BENCH_PYSPY"], "--"] + cmd
    proc = subprocess.Popen(cmd,
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    scheme = "https" if tls != "http" else "http"
    url = f"{scheme}://127.0.0.1:{port}"
    ctx = None
    if scheme == "https":
        import ssl

        ctx = ssl._create_unverified_context()
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/status", timeout=1, context=ctx).read()
            return proc, url, ctx
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("server died: " + proc.stderr.read().decode()[-2000:]) from None
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("server did not start")


def fetch_stats(url, ctx, t0, t1):
    data = json.loads(urllib.request.urlopen(f"{url}/_bench/stats?from={t0}&to={t1}", timeout=30,
                                             context=ctx).read())
    return data


# ------------------------------------------------------------------ one sweep point
def run_point(n, args):
    import psutil

    port = free_port()
    proc, url, ctx = start_server(port, args.tls)
    sp = psutil.Process(proc.pid)
    if os.environ.get("BENCH_PYSPY"):
        time.sleep(0.5)
        sp = sp.children()[0]
    mpx = mp.get_context("spawn")
    q = mpx.Queue()
    mgr = mpx.Manager()
    probe = mgr.dict()
    lobby_ready = mpx.Event()
    workers = max(1, min(n, args.workers))
    groups = [list(range(n))[w::workers] for w in range(workers)]
    connect_budget = 2.0 + n * 0.03
    t_start = pc() + int(connect_budget * 1e9)
    t_win0 = t_start + int(args.warmup * 1e9)
    t_win1 = t_win0 + int(args.seconds * 1e9)
    procs = []
    if not args.no_lobby:
        lp = mpx.Process(target=lobby_worker, args=(url, t_win0, t_win1, q, lobby_ready))
        lp.start()
        procs.append(lp)
        lobby_ready.wait(15)
    for g in groups:
        p = mpx.Process(target=phone_worker, args=(g, url, args.rate, t_start, t_win0, t_win1, q,
                                                   probe if 0 in g else None,
                                                   getattr(args, "batch", False)))
        p.start()
        procs.append(p)
    # CPU sample over the measurement window
    while pc() < t_win0:
        time.sleep(0.005)
    c0 = sp.cpu_times()
    w0 = time.perf_counter()
    while pc() < t_win1:
        time.sleep(0.01)
    c1 = sp.cpu_times()
    w1 = time.perf_counter()
    server_cpu = 100.0 * ((c1.user + c1.system) - (c0.user + c0.system)) / (w1 - w0)
    results = [q.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(10)
    time.sleep(0.3)
    stats = fetch_stats(url, ctx, t_win0, t_win1)
    proc.send_signal(__import__("signal").SIGINT)
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
    mgr.shutdown()

    sent = sum(r["sent"] for k, r in results if k == "phones")
    rtt = [x for k, r in results if k == "phones" for x in r["rtt"]]
    errors = sum(r["errors"] for k, r in results if k == "phones")
    err_samples = [e for k, r in results if k == "phones" for e in r.get("error_samples", [])]
    client_cpu = sum(r["cpu_s"] for k, r in results) / args.seconds * 100
    probe_sent = {}
    for k, r in results:
        if k == "phones" and "probe" in r:
            probe_sent = r["probe"]
    lobby = next((r for k, r in results if k == "lobby"), None)
    echo_lat = []
    if lobby:
        for v, t in lobby["arrivals"]:
            ts = probe_sent.get(v)
            if ts is not None and t_win0 <= ts < t_win1 and 0 <= t - ts < 5e9:
                echo_lat.append(t - ts)
    lat = stats["lat_ns"]
    point = {
        "clients": n,
        "sent": sent,
        "received": stats["received"],
        "applied": stats["applied"],
        "dropped": max(0, sent - stats["received"]),
        "coalesced": max(0, stats["received"] - stats["applied"]),
        "sent_per_s": round(sent / args.seconds, 1),
        "applied_per_s": round(stats["applied"] / args.seconds, 1),
        "apply_ms": summarize_ms(lat),
        "ping_rtt_ms": summarize_ms(rtt),
        "lobby_echo_ms": summarize_ms(echo_lat),
        "lobby_echoes": lobby["echoes"] if lobby else None,
        "server_cpu_pct": round(server_cpu, 1),
        "client_cpu_pct": round(client_cpu, 1),
        "client_errors": errors,
        "client_error_samples": err_samples,
        "apply_ms_sketch": sketch_ms(lat),
    }
    if args.raw:
        point["apply_ns_raw"] = lat
    return point


def fmt(v):
    return "-" if v is None else f"{v:.2f}"


def print_table(label, points):
    hdr = (f"{'N':>4} {'sent/s':>8} {'appl/s':>8} {'p50':>6} {'p95':>6} {'p99':>6} {'max':>7} "
           f"{'ping50':>6} {'ping99':>6} {'lobby50':>7} {'lobby99':>7} {'drop%':>6} {'srvCPU':>6} {'err':>3}")
    print(f"\n== {label}  (apply latency ms: client emit -> backend apply)")
    print(hdr)
    for p in points:
        a, r, e = p["apply_ms"], p["ping_rtt_ms"], p["lobby_echo_ms"]
        drop = 100.0 * p["dropped"] / p["sent"] if p["sent"] else 0
        print(f"{p['clients']:>4} {p['sent_per_s']:>8.0f} {p['applied_per_s']:>8.0f} {fmt(a.get('p50')):>6} "
              f"{fmt(a.get('p95')):>6} {fmt(a.get('p99')):>6} {fmt(a.get('max')):>7} {fmt(r.get('p50')):>6} "
              f"{fmt(r.get('p99')):>6} {fmt(e.get('p50')):>7} {fmt(e.get('p99')):>7} {drop:>6.2f} "
              f"{p['server_cpu_pct']:>6.0f} {p['client_errors']:>3}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clients", default="1,4,8,16,32,64,128", help="comma-separated N values")
    ap.add_argument("--seconds", type=float, default=10.0, help="measurement window per N")
    ap.add_argument("--warmup", type=float, default=1.5)
    ap.add_argument("--rate", type=float, default=60.0, help="stick updates per second per phone")
    ap.add_argument("--workers", type=int, default=4, help="client processes for phones")
    ap.add_argument("--tls", choices=("http", "selfsigned"), default="http")
    ap.add_argument("--no-lobby", action="store_true")
    ap.add_argument("--batch", action="store_true",
                    help="phones send all analog changes of a frame as ONE {type:'batch'} emit")
    ap.add_argument("--label", default="run")
    ap.add_argument("--raw", action="store_true", help="store every latency sample in the JSON")
    args = ap.parse_args(argv)

    ns = [int(x) for x in args.clients.split(",") if x.strip()]
    points = []
    for n in ns:
        print(f"  running N={n} ...", flush=True)
        points.append(run_point(n, args))
        print_table(args.label, points[-1:])
    os.makedirs(RESULTS, exist_ok=True)
    meta = {
        "label": args.label, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "args": vars(args), "python": sys.version.split()[0], "platform": platform.platform(),
        "cpu": _cpu_name(), "cpus": os.cpu_count(),
    }
    path = os.path.join(RESULTS, f"{args.label}.json")
    with open(path, "w") as f:
        json.dump({"meta": meta, "points": points}, f, indent=1)
    print_table(args.label, points)
    print(f"\n  saved {os.path.relpath(path, ROOT)}")
    return 0


def _cpu_name():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor()


if __name__ == "__main__":
    raise SystemExit(main())
