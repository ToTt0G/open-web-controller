# Performance: input latency and how many phones one PC can handle

**Short version:** on one i7-2600K core the server now handles **16 phones with p99 under 10 ms** and
**32 phones with p99 around 40 ms**. Before these changes it collapsed at 16 phones, with inputs
arriving **10 seconds** late. With 4 phones, p99 latency from the phone's send to the virtual pad
went from 7.2 ms to **1.8 ms**.

All numbers are localhost measurements. On a real phone the Wi‑Fi hop usually adds 2–20 ms, and
that is usually the largest part of the lag (see [Tips for the lowest lag](#tips-for-the-lowest-lag)).

## How it is measured

```bash
pip install -r requirements-bench.txt
python -m bench.run --clients 1,4,16,64 --seconds 10 --label mylabel   # table + bench/results/mylabel.json
python -m bench.run --clients 8 --tls selfsigned                       # the same over HTTPS
python -m bench.run --clients 8 --batch                                # phones send one batched emit per frame
pytest -m perf                                                         # 8-phone regression test (p99 < 25 ms)
BENCH_PYSPY=/tmp/prof.txt python -m bench.run --clients 32             # py-spy profile of the server
python -m bench.profile_summary /tmp/prof.txt
```

- **Server:** `bench/server_proc.py` runs the real app in its own process through the same `owc.server.serve()`
  entry point as `owc`. It uses a `bench` backend: a `DemoPad` that timestamps every `pad.apply()`.
- **Phones:** N python-socketio asyncio clients spread over 4 processes, connected over a real
  **WebSocket** (`transports=['websocket']`). Each phone sends:
  - a stick update every frame at 60 Hz (a circle plus noise, so the value always changes)
  - an A then B press/release burst every 250 ms
  - a 10-step right-trigger slide every 2 s
  - one `ping` with an ack per second

  That is about 80 messages per second per phone, more than a real thumb produces.
- **Lobby:** one TV client in its own process receives every `controller_input` echo.
- **Latency:** each payload carries `_t = time.perf_counter_ns()` from just before `emit`. The server
  ignores unknown keys. The bench pad records `apply_time - _t`. On Linux `perf_counter_ns` is
  CLOCK_MONOTONIC, which all processes share, so this is a true cross-process measurement of
  send → JSON → Socket.IO → handler → hub → backend apply. It includes time spent queued in the
  client's own event loop.
- **Lobby echo:** phone 0 also sends left-trigger "probe" values. The lobby matches each one it
  receives back to its send time.
- **Other metrics:**
  - `dropped`: sent but never received.
  - `coalesced`: received but no driver call was needed, because the combined pad state did not
    change. Several phones on one slot cause this.
  - Server CPU: 100 % = one core.
  - Each N uses a fresh server, a 1.5 s warm-up, then an 8 s measurement window.
- **Hardware:** Intel i7-2600K (4 cores / 8 threads, 2011), Linux 6.8, Python 3.12, Flask-SocketIO 5.7,
  python-socketio 5.18, `async_mode='threading'` (werkzeug + simple-websocket).

**Caveat:** this machine is shared. During some runs another job was rendering video on about 5 cores,
with load averages of 10–19. The numbers then shifted by up to 5×, even for N=1. Treat any two
numbers as comparable only when they were run back to back. The "interleaved A/B" table ran the
old and new code alternately under the same load. Each JSON file in `bench/results/` records how
it was run.

## Results

Latency is in ms from the phone's send to the backend apply. "collapse" means the server fell
behind and latency kept growing; in those runs most inputs arrived seconds late or never.

### Original code vs. final, quiet machine

| N phones | before p50 / p95 / p99 | after p50 / p95 / p99 | after max | server CPU before → after |
|---:|---|---|---:|---|
| 1  | 1.25 / 4.48 / 6.49   | **0.91 / 1.57 / 1.96** | 4.0 | 8 % → 7 % |
| 4  | 1.17 / 4.85 / 7.21   | **0.73 / 1.41 / 1.82** | 2.5 | 26 % → 19 % |
| 8  | 2.54 / 39.9 / 92.9   | **0.70 / 2.09 / 3.25** | 8.6 | 51 % → 27 % |
| 16 | collapse (p50 8.8 s) | **0.54 / 2.71 / 7.86** | 41 | 73 % → 36 % |
| 32 | collapse, 61 % dropped | 1.01 / 17.4 / 41.7 | 121 | 67 % → 69 % |
| 48 | –                    | 7.4 / 122 / 218 | 411 | → 95 % |
| 64 | –                    | collapse | | |

Source files: `baseline-quiet.json` and `final.json`. The first baseline, `baseline.json`, was
taken on a quieter box. It showed the original code at 1.09 / 2.59 / 3.60 ms with 4 phones,
collapsing between 16 phones (p99 65 ms) and 32 phones (10 s, 11 % dropped).

**Most phones within a 10 ms p99 budget:** 4–8 before, **16 after**. With 32 phones p99 is still
well under the 100 ms where lag becomes obvious. Real use has at most 4 players, but a party can
have several phones sharing a pad.

An independent review measured the pre-change server with 4 phones at p99 **15.96 ms**. The final
server gives **1.82 ms** in the same situation.

### Interleaved A/B under heavy background load (load avg 12–17)

| N | original p50 / p99 | final p50 / p99 |
|---:|---|---|
| 1  | 1.43 / 10.3 | 0.74 / 5.8 |
| 8  | 2.28 / 48.1 | 0.67 / 5.2 |
| 16 | collapse (10.7 s) | 1.43 / 28.1 |
| 24 | collapse | 2.67 / 27.9 |
| 32 | collapse | 2.91 / 99.3 |
| 48 | collapse (60 % dropped) | collapse (2 s) |

Source files: `ab-base-*.json` and `ab-final-*.json`.

### Each change on its own (`r*.json`)

| Round | Change | Result |
|---|---|---|
| baseline | – | The server spends about 430 µs of CPU per message, so it saturates around 2.3k msg/s (16–32 phones). |
| r1 | `async_handlers=False`: run events inline on each connection's thread instead of spawning a thread per message | Throughput about the same. **Kept** because it also fixes ordering: with one thread per message, a quick press and release could reach the pad in the wrong order. |
| r2 | Hot-path `input` and `ping` registered on the raw python-socketio server, skipping Flask-SocketIO's per-event Flask request context. Lobby echo throttled with a leading edge (first echo immediate, then ≤60 Hz per slot, latest value wins) and skipped when no lobby is connected | **Server CPU halved** (16 phones: 86 % → 37 %). 32 phones went from collapse to p99 64 ms. 8 phones: p99 4.96 → 3.72 ms. **Kept.** |
| r3a | TCP_NODELAY on every accepted socket | No change on loopback, as expected: loopback does not delay ACKs the way Wi‑Fi does. **Kept** because on a LAN, Nagle plus delayed ACK can hold a 60-byte frame for tens of ms. |
| r3b | `sys.setswitchinterval(1 ms)` (GIL hand-off) | **Rejected.** 32 phones got worse: p99 982 ms against 96 ms, from more GIL thrash. |
| r4 | Hub rework: slot→members index (no O(N) scan per input), per-slot locks, and no driver call when the combined state did not change | Less CPU in the app's own code and fewer driver writes, especially with several phones per slot. Latency was within noise on a loaded box. **Kept.** Note: r4 ran before a fix in the harness itself (a stale timestamp after skipped applies inflated its max values). |
| final | Review fixes: batch input, input lease, device reclaim, rollback on a failed slot switch, uinput writes only what changed | See the tables above. |

### Ping RTT and lobby echo (final, quiet machine)

| | 1 phone | 8 phones | 16 phones | 32 phones |
|---|---|---|---|---|
| ping RTT p50 / p99 (ms) | 1.39 / 2.59 | 0.95 / 6.78 | 0.88 / 6.89 | 1.21 / 35.2 |
| lobby echo p50 / p99 (ms) | 10.7 / 19.3 | 11.3 / 19.9 | 10.9 / 22.1 | 16.3 / 211 |

The lobby echo is deliberately throttled to 60 Hz per slot, which adds 0–17 ms. That costs
nothing for gameplay: the lobby only displays activity, and it can no longer slow down input
handling. The original code echoed every input at about 3 ms, but the echoes took about 12 % of
server CPU and stopped working entirely under load.

### HTTPS vs HTTP (run back to back, load ~10)

| N | HTTP p50 / p95 / p99 | HTTPS p50 / p95 / p99 |
|---:|---|---|
| 1  | 0.88 / 1.56 / 1.82 | 0.86 / 3.82 / 4.44 |
| 8  | 0.88 / 1.87 / 2.66 | 0.81 / 3.21 / 5.10 |
| 16 | 0.91 / 4.24 / 7.02 | 0.95 / 5.00 / 12.3 |

TLS adds nothing at the median and roughly 1–5 ms at the tail. That cost is small next to Wi‑Fi,
so the default zero-cert HTTPS mode (needed for PWA, wake lock and gyro) is the right choice.

### Batched client (`--batch`)

With `--batch`, a phone sends one `{type:'batch'}` emit per frame for all analog controls and
sends button presses on their own. Results with 4 / 8 / 16 phones: p99 3.9 / 4.7 / 10.9 ms (load
~11). That is the same as single messages within noise. The bench changes only one stick per
frame, so batching saves little here. The real gain is correctness: several volatile emits in a
row lose every packet after the first. It also means one backend update per frame when both
sticks and a trigger move together.

### v2.1.0 check (8 player slots, PC-controller polling)

`python -m bench.run --clients 1,8 --seconds 5 --label v21-check` (`v21-check.json`, load avg ~8.6):

| Phones | apply p50 | p95 | p99 | ping p50 | lobby p50 / p99 | drops |
| --- | --- | --- | --- | --- | --- | --- |
| 1 (final) | 0.91 | 1.57 | 1.96 | 1.39 | 10.7 / 19.3 | 0 |
| 1 (v2.1) | 0.91 | 1.57 | 2.02 | 1.43 | 9.3 / 18.9 | 0 |
| 8 (final) | 0.70 | 2.09 | 3.25 | 0.95 | 11.3 / 19.9 | 0 |
| 8 (v2.1) | 0.87 | 2.19 | 2.96 | 1.44 | 11.8 / 19.3 | 0 |

Server CPU at 8 phones read 47 % here vs 27 % in `final.json`, but a paired A/B against the 2.0 code
under the same load gave 40 % / 40 % (2.0) and 40 % / 39 % (2.1): the difference is host load, not
this release. Nothing on the input path changed; host-controller detection runs on its own thread
every 3 s and `host_info` is only computed on connect, slot changes and poll changes.

## Where the time goes now

In a py-spy profile at 32 phones:

- The Socket.IO/Engine.IO/wsproto stack accounts for about 75 % of server CPU: packet decoding,
  JSON, websocket framing, and one werkzeug thread per connection.
- The app's own handler (`sanitize_input` plus the hub) accounts for about 20 %.

The next big step would be an asyncio server (python-socketio `AsyncServer` on aiohttp or
uvicorn). It runs on one event loop, so there are no per-connection threads and no GIL hand-offs.
It was **not** attempted in this round. It would mean rewriting the Flask routes, the dual-port
TLS/HTTP setup and the Flask-SocketIO test client tests. The 4-player use case already sits
around 2 ms p99. If more phones are ever needed, prototype it with this bench first.

## Robustness fixes that also reduce perceived lag

- **Batch input** (`{type:'batch', inputs:[...]}`, at most 16 items): every analog control that
  changed in a frame goes in one packet and triggers one backend update.
- **Silent Wi‑Fi loss:** the Engine.IO heartbeat is now 2 s / 3 s (it was 25 s / 20 s). An input
  lease releases held inputs when a phone has been silent for 1.5 s **and** has left a heartbeat
  unanswered for more than 1 s. Before, a phone that walked out of range kept a button held for
  60 s. A healthy phone holding a button still is never released.
- **Slot changes:**
  - Driver open/close runs only under that slot's lock, never under the global lock, so a slow
    ViGEm/uinput call cannot stall other players joining.
  - A failed slot switch keeps the old, working pad.
- **Reconnects:** a reconnecting phone (connect `auth: {device, slot}`) gets its own pad back and
  never silently shares someone else's.
- **uinput (Linux):** only changed events are written, followed by one SYN_REPORT. Before, every
  update wrote about 20 events. Force-feedback rumble is forwarded to the phone (best effort).

## Tips for the lowest lag

- Use **5 GHz Wi‑Fi** (or 6 GHz). 2.4 GHz is crowded and adds jitter.
- Put the **PC on Ethernet**, so only the phone's hop is wireless.
- Keep phones **near the router**, with few walls in between.
- **Turn off battery saver / low-power mode** on the phone. It throttles the browser's timers and
  radio.
- Keep the controller page in the **foreground**, with the screen on (the app requests a wake lock).
- On a slow PC, **close the lobby page** while playing. It is display-only, and the server does no
  lobby work at all when no lobby is connected.
- Avoid VPNs on the phone or PC. Traffic has to stay on the LAN.
- Check the latency badge in the app: under 10 ms on good Wi‑Fi is normal. Spikes above 50 ms
  almost always come from Wi‑Fi interference or distance.
