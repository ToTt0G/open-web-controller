"""Flask + Socket.IO server.

Socket.IO protocol (see .owc-contract.md):

client -> server
    input              {type:'button', button, pressed} | {type:'stick', stick, x, y}
                       | {type:'trigger', trigger, value}
                       | {type:'batch', inputs:[<up to 16 of the above>]}  (applied in order; one
                         backend update, plus one extra per repeated edge of the same button)
    connect auth       {device: <stable per-device id>, slot: <last slot>}  (optional; reclaims own pad)
    select_controller  {controller: 1..players_max}
    ping               (ack) -> {t: server_time_ms}
    join_lobby         (lobby only)

server -> client
    server_info          {version, backend, players_max}
    host_info            {players_max, pc_controllers (0..8), pc_controller_names:[str],
                          pad_types:{"1": "xbox"|"ds4"|"uinput"|"demo"|null, ...},
                          display:{"1": <player number shown for that slot>|null, ...}}  (on connect,
                         to everyone incl. lobby; again whenever any of it changes)
    controller_assigned  {controller, success, auto_assigned?, backend, pad_type, display, error?}
    controller_status    {"1": n_clients, ..., "<players_max>": n}   (plain ints per slot)
    client_count         int (number of connected phones, lobby screens excluded)
    rumble               {controller, large, small}  (only to the phones on that slot)
    resync               (no payload) the input lease released this phone's held inputs after a
                         network stall and the phone is talking again: re-send everything still held
    controller_input     {controller, input}         (only to the 'lobby' room; throttled to <=60 Hz
                                                      per slot, sticks/triggers latest-wins, buttons all kept)
"""

from __future__ import annotations

import logging
import math
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from io import BytesIO

from flask import Flask, jsonify, render_template, request, send_file, send_from_directory
from flask_socketio import SocketIO, join_room

from . import __version__
from .backends import BUTTONS, Backend, BackendError, DemoBackend, Pad, PadState, make_host_detector
from .net import get_local_ip, get_mkcert_ca_path

log = logging.getLogger("owc")

MAX_PLAYERS = 8  # upper bound and default for phone slots (--max-players 1..8)
MAX_PC_CONTROLLERS = 8  # PC controllers counted before the phones (override, env and detection)


def clamp_pc(n) -> int:
    try:
        return max(0, min(MAX_PC_CONTROLLERS, int(n)))
    except (TypeError, ValueError):
        return 0
SLOTS = range(1, MAX_PLAYERS + 1)
HOST_POLL_INTERVAL = 3.0  # s between checks for controllers attached to the host PC


def resource_dir() -> str:
    """Directory that contains templates/ and static/.

    PyInstaller bundle -> sys._MEIPASS; installed wheel -> the owc package (files are
    force-included there); source checkout -> repository root.
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS  # type: ignore[attr-defined]
    pkg = os.path.dirname(os.path.abspath(__file__))
    if os.path.isdir(os.path.join(pkg, "templates")):
        return pkg
    return os.path.dirname(pkg)


# ---------------------------------------------------------------- input validation
def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) else None


MAX_BATCH = 16


def _sanitize_one(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    kind = data.get("type", "button")
    if kind == "button":
        btn = data.get("button")
        pressed = data.get("pressed", False)
        if not isinstance(btn, str) or btn.lower() not in BUTTONS:
            return None
        if not isinstance(pressed, (bool, int)) or isinstance(pressed, float):
            return None
        return {"type": "button", "button": btn.lower(), "pressed": bool(pressed)}
    if kind == "stick":
        stick = data.get("stick", "left")
        x, y = _num(data.get("x", 0)), _num(data.get("y", 0))
        if stick not in ("left", "right") or x is None or y is None:
            return None
        return {"type": "stick", "stick": stick,
                "x": max(-1.0, min(1.0, x)), "y": max(-1.0, min(1.0, y))}
    if kind == "trigger":
        trig, value = data.get("trigger"), _num(data.get("value", 0))
        if trig not in ("left", "right") or value is None:
            return None
        return {"type": "trigger", "trigger": trig, "value": max(0.0, min(1.0, value))}
    return None


def sanitize_input(data) -> dict | None:
    """Validate an `input` payload. Returns a clean dict or None to ignore it.

    `{type:'batch', inputs:[...]}` carries up to MAX_BATCH stick/trigger/button payloads that
    are applied in order with ONE backend update; invalid items are dropped, nested batches
    are not allowed, and an empty result is ignored.
    """
    if isinstance(data, dict) and data.get("type") == "batch":
        items = data.get("inputs")
        if not isinstance(items, list):
            return None
        clean = [c for c in (_sanitize_one(i) for i in items[:MAX_BATCH]) if c is not None]
        return {"type": "batch", "inputs": clean} if clean else None
    return _sanitize_one(data)


def parse_slot(data, max_players: int = MAX_PLAYERS) -> int | None:
    raw = data.get("controller") if isinstance(data, dict) else data
    if isinstance(raw, bool):
        return None
    if isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    if isinstance(raw, int) and 1 <= raw <= max_players:
        return raw
    return None


# ---------------------------------------------------------------- state
@dataclass
class ClientInput:
    buttons: set = field(default_factory=set)
    axes: dict = field(default_factory=lambda: dict.fromkeys(("lx", "ly", "rx", "ry", "lt", "rt"), 0.0))


class ControllerHub:
    """Thread-safe player/slot/pad bookkeeping. One virtual pad per occupied slot.

    Several phones may share a slot: buttons are OR-ed, each axis takes the
    value with the largest magnitude. Removing a client therefore releases
    exactly what that client was holding (no stuck buttons).

    Locking: each slot has a lock guarding that slot's pad and its driver I/O; the
    global `lock` only guards the membership dicts and is never held across driver
    I/O. Lock order is always slot -> global. `members` values are tuples that are
    swapped atomically, so readers never see a half-updated list. The hot path
    (`apply_input`) takes only its slot lock, so a slow pad never stalls other players.
    """

    AXES = ("lx", "ly", "rx", "ry", "lt", "rt")
    MAX_DEVICES = 256

    def __init__(self, backend: Backend, on_rumble=None, on_slot_empty=None, max_players: int = MAX_PLAYERS,
                 pc_count=None):
        if not 1 <= max_players <= MAX_PLAYERS:
            raise ValueError(f"max_players must be 1..{MAX_PLAYERS}")
        self.max_players = max_players
        self.slots = range(1, max_players + 1)
        self.backend = backend
        self.on_rumble = on_rumble
        self.on_slot_empty = on_slot_empty
        self.lock = threading.RLock()
        self.slot_locks = {n: threading.RLock() for n in self.slots}
        self.assign: dict[str, int] = {}
        self.members: dict[int, tuple] = {n: () for n in self.slots}
        self.inputs: dict[str, ClientInput] = {}
        self.pads: dict[int, Pad] = {}
        self.applied: dict[int, PadState] = {}
        self.errors: dict[int, str] = {}
        self.last_seen: dict[str, float] = {}
        self.device_of: dict[str, str] = {}  # sid -> device id
        self.device_sid: dict[str, str] = {}  # device id -> live sid
        self.device_slot: dict[str, int] = {}  # device id -> last slot
        # sid -> slot it is joining while that slot's pad is being created (counted as occupied)
        self.reserved: dict[str, int] = {}
        self.removed: dict[str, None] = {}  # recently removed sids (bounded): never commit them
        # sids whose held inputs were released by the input lease; their next message triggers `resync`
        self.expired: set[str] = set()
        self.shutting_down = False  # set by close_all(): no new pads, assignments or inputs
        # Player number shown for each slot (see _number). Set when the slot's pad is created and kept
        # until the pad closes, so PC controllers coming and going never renumber live players.
        self.display: dict[int, int] = {}
        self.pc_count = pc_count or (lambda: 0)  # () -> controllers attached to the PC right now

    MAX_REMOVED = 4096

    # -- queries
    def clients_on(self, slot: int) -> list[str]:
        return list(self.members.get(slot, ()))

    def status(self) -> dict:
        return {str(n): len(self.members[n]) for n in self.slots}

    def pad_type(self, slot: int | None) -> str | None:
        pad = self.pads.get(slot) if slot is not None else None
        return None if pad is None else getattr(pad, "pad_type", self.backend.name)

    def pad_types(self) -> dict:
        pads = dict(self.pads)  # snapshot; never blocks on a slot lock
        return {str(n): (getattr(pads[n], "pad_type", self.backend.name) if n in pads else None)
                for n in self.slots}

    def displays(self) -> dict:
        shown = dict(self.display)
        return {str(n): shown.get(n) for n in self.slots}

    def _number(self, slot: int, pad) -> None:
        """Pick the player number shown for a new pad. An Xbox 360 pad whose XInput user index is
        known shows index + 1 (what XInput games call it). Otherwise: the PC controllers present
        now, plus the live phone slots below this one, plus one, bumped past numbers in use."""
        idx = getattr(pad, "xinput_index", None)
        try:
            pc = clamp_pc(self.pc_count())
        except Exception:
            pc = 0
        with self.lock:
            taken = {d for n, d in self.display.items() if n != slot}
            if isinstance(idx, int) and 0 <= idx < 4:
                self.display[slot] = idx + 1
                return
            d = pc + sum(1 for n in self.display if n < slot) + 1
            while d in taken:
                d += 1
            self.display[slot] = d

    def _occupants(self, slot: int) -> set[str]:
        """Members plus sids with a pending (not yet committed) reservation. Caller holds self.lock."""
        return {*self.members[slot], *(s for s, n in self.reserved.items() if n == slot)}

    def next_free_slot(self) -> int:
        with self.lock:
            return min(self.slots, key=lambda n: (len(self._occupants(n)), n))

    def holding(self, sid: str) -> bool:
        ci = self.inputs.get(sid)
        return ci is not None and (bool(ci.buttons) or any(ci.axes.values()))

    # -- pads (caller holds the slot lock)
    def _ensure_pad(self, slot: int) -> bool:
        if self.shutting_down:
            self.errors[slot] = "server is shutting down"
            return False
        if slot in self.pads:
            return True
        try:
            self.pads[slot] = pad = self.backend.open(slot, self.on_rumble)
            self._number(slot, pad)
            self.applied.pop(slot, None)
            self.errors.pop(slot, None)
            log.info("  + virtual controller %d connected (%s)", slot, self.backend.name)
            return True
        except BackendError as e:
            self.errors[slot] = str(e)
            log.error("  x controller %d: %s", slot, e)
            return False

    def _close_pad(self, slot: int) -> None:
        pad = self.pads.pop(slot, None)
        self.applied.pop(slot, None)
        with self.lock:
            self.display.pop(slot, None)
        if pad is not None:
            try:
                pad.close()
                log.info("  - virtual controller %d disconnected", slot)
            except Exception as e:
                log.warning("  x error closing controller %d: %s", slot, e)

    def _refresh(self, slot: int) -> None:
        """Recompute the slot's combined state and push it to the pad (only if it changed)."""
        pad = self.pads.get(slot)
        if pad is None:
            return
        sids = self.members.get(slot, ())
        if len(sids) == 1:  # common case: one phone per pad
            ci = self.inputs.get(sids[0]) or ClientInput()
            state = PadState(frozenset(ci.buttons), **ci.axes)
        else:
            buttons: set = set()
            axes = dict.fromkeys(self.AXES, 0.0)
            for sid in sids:
                ci = self.inputs.get(sid)
                if ci is None:
                    continue
                buttons |= ci.buttons
                for k, v in ci.axes.items():
                    if abs(v) > abs(axes[k]):
                        axes[k] = v
            state = PadState(buttons=frozenset(buttons), **axes)
        if self.applied.get(slot) == state:
            return  # nothing changed -> no driver call
        try:
            pad.apply(state)
            self.applied[slot] = state
        except Exception as e:
            log.warning("  x controller %d update failed: %s", slot, e)

    def _settle(self, slot: int) -> None:
        """After a member left `slot`: refresh its pad, or close it if nobody is left."""
        emptied = False
        with self.slot_locks[slot]:
            with self.lock:
                busy = bool(self.members[slot]) or slot in self.reserved.values()
            if busy:
                self._refresh(slot)
            elif slot in self.pads or self.applied.get(slot) is not None:
                self._close_pad(slot)
                emptied = True
            else:
                emptied = True
        if emptied and self.on_slot_empty is not None:
            self.on_slot_empty(slot)

    # -- devices (stable per-phone id sent in the connect auth)
    def bind_device(self, sid: str, device: str | None) -> str | None:
        """Remember sid's device id; returns a stale sid of the same device (to be dropped)."""
        if not device:
            return None
        with self.lock:
            stale = self.device_sid.get(device)
            self.device_sid[device] = sid
            self.device_of[sid] = device
            if len(self.device_slot) > self.MAX_DEVICES:
                self.device_slot.pop(next(iter(self.device_slot)))
        return stale if stale != sid else None

    def reclaim_slot(self, device: str | None, wanted: int | None, ignore: str | None = None) -> int | None:
        """Slot this device should get back: its last slot (or `wanted`) if nobody else is on it."""
        with self.lock:
            prev = self.device_slot.get(device) if device else None
            for slot in (prev, wanted):
                if slot is not None and not [s for s in self._occupants(slot) if s != ignore]:
                    return slot
        return None

    # -- mutations
    def assign_client(self, sid: str, slot: int | None = None, *, device: str | None = None,
                      wanted: int | None = None, ignore: str | None = None) -> tuple[int, bool]:
        """Move/assign sid to `slot`. If None: the device's own slot back (see reclaim_slot), else the
        least-used one. The slot is reserved under the global lock *before* the slow pad creation, so
        phones joining at the same moment spread out. On failure the old assignment is kept."""
        with self.lock:
            if sid in self.removed or self.shutting_down:
                return slot or 0, False
            if slot is None:
                slot = self.reclaim_slot(device, wanted, ignore) or self.next_free_slot()
            self.reserved[sid] = slot
        old = None
        committed = False
        vacated = self._vacate(sid, slot)
        try:
            with self.slot_locks[slot]:
                if not self._ensure_pad(slot):  # driver I/O under the slot lock only
                    return slot, False
                with self.lock:  # commit (no I/O)
                    self.reserved.pop(sid, None)
                    if sid in self.removed:  # disconnected while the pad was being created
                        return slot, False
                    committed = True
                    old = self.assign.get(sid)
                    self.assign[sid] = slot
                    if sid not in self.members[slot]:
                        self.members[slot] = (*self.members[slot], sid)
                    if old is not None and old != slot:
                        self.members[old] = tuple(s for s in self.members[old] if s != sid)
                    self.inputs[sid] = ClientInput()  # changing slot drops anything held
                    self._stamp(sid)
                    dev = self.device_of.get(sid)
                    if dev:
                        self.device_slot.pop(dev, None)
                        self.device_slot[dev] = slot
                self._refresh(slot)
        finally:
            with self.lock:
                if self.reserved.get(sid) == slot:
                    del self.reserved[sid]
            if not committed:
                self._settle(slot)  # unplug a pad nobody ended up on (no-op if others use it)
                if vacated is not None:
                    self._return_to(sid, vacated)
        if vacated is not None:
            self._settle(vacated)
        elif old is not None and old != slot:
            self._settle(old)
        return slot, True

    def _vacate(self, sid: str, slot: int) -> int | None:
        """Moving to another slot while alone on an Xbox 360 pad: unplug that pad first, so the new
        pad's type and XInput index are chosen with the index it held free (else the mover's own
        outgoing pad makes the new one a DualShock 4 and leaves its XInput index unused). Returns the
        vacated slot (sid is detached from it), or None if nothing was done."""
        old = self.assign.get(sid)
        if old is None or old == slot or getattr(self.pads.get(old), "pad_type", None) != "xbox":
            return None
        with self.slot_locks[old]:
            with self.lock:
                if (self.assign.get(sid) != old or self.members[old] != (sid,) or sid in self.removed
                        or old in self.reserved.values()):
                    return None
                del self.assign[sid]
                self.members[old] = ()
                self.inputs[sid] = ClientInput()
            self._close_pad(old)
        return old

    def _return_to(self, sid: str, old: int) -> None:
        """Roll back a failed move after _vacate: put sid back on its old slot with a new pad."""
        with self.slot_locks[old]:
            with self.lock:
                if sid in self.removed or sid in self.assign or self.shutting_down:
                    return
                self.assign[sid] = old
                self.members[old] = (*self.members[old], sid)
                self.inputs[sid] = ClientInput()
                self._stamp(sid)
            self._ensure_pad(old)  # if this fails too, the next input retries it

    def remove_client(self, sid: str) -> int | None:
        with self.lock:
            self.removed[sid] = None
            if len(self.removed) > self.MAX_REMOVED:
                self.removed.pop(next(iter(self.removed)))
            self.reserved.pop(sid, None)
            slot = self.assign.pop(sid, None)
            if slot is not None:
                self.members[slot] = tuple(s for s in self.members[slot] if s != sid)
            self.inputs.pop(sid, None)
            self.last_seen.pop(sid, None)
            self.expired.discard(sid)
            dev = self.device_of.pop(sid, None)
            if dev and self.device_sid.get(dev) == sid:
                del self.device_sid[dev]
        if slot is not None:
            self._settle(slot)
        return slot

    def replace_client(self, stale: str, sid: str) -> int | None:
        """Same phone reconnected while its old socket is still registered: hand the old sid's slot
        to `sid` in place (the pad stays plugged in, no unplug/replug), neutralizing whatever the old
        socket held. Returns the slot, or None if `stale` had no committed slot (caller falls back to
        remove + assign)."""
        slot = self.assign.get(stale)
        if slot is None:
            return None
        with self.slot_locks[slot]:
            with self.lock:
                if self.assign.get(stale) != slot or sid in self.removed or self.shutting_down:
                    return None
                self.removed[stale] = None
                if len(self.removed) > self.MAX_REMOVED:
                    self.removed.pop(next(iter(self.removed)))
                del self.assign[stale]
                self.reserved.pop(stale, None)
                self.reserved.pop(sid, None)
                old = self.assign.get(sid)
                if old is not None and old != slot:  # pragma: no cover - a brand-new sid has no slot
                    self.members[old] = tuple(s for s in self.members[old] if s != sid)
                self.members[slot] = tuple(sid if s == stale else s for s in self.members[slot] if s != sid)
                if sid not in self.members[slot]:
                    self.members[slot] = (*self.members[slot], sid)
                self.assign[sid] = slot
                self.inputs.pop(stale, None)
                self.inputs[sid] = ClientInput()
                self.last_seen.pop(stale, None)
                self._stamp(sid)
                self.expired.discard(stale)
                self.expired.discard(sid)
                dev = self.device_of.pop(stale, None)
                if dev:
                    self.device_slot.pop(dev, None)
                    self.device_slot[dev] = slot
            self._refresh(slot)  # releases anything the old socket was holding
        return slot

    def apply_input(self, sid: str, clean: dict) -> int | None:
        slot = self.assign.get(sid)
        if slot is None or self.shutting_down:
            return None
        with self.slot_locks[slot]:
            if self.assign.get(sid) != slot:  # moved/removed concurrently: drop this input
                return None
            if slot not in self.pads and not self._ensure_pad(slot):
                return None
            ci = self.inputs.get(sid)
            if ci is None:
                return None
            self._stamp(sid)
            edged: set = set()  # buttons that already changed in this batch
            for item in clean["inputs"] if clean["type"] == "batch" else (clean,):
                kind = item["type"]
                if kind == "button" and item["button"] in edged:
                    # Second edge of the same button in one batch (a quick tap): push the first edge
                    # to the pad so the game sees the press, not just the final state.
                    self._refresh(slot)
                    edged.clear()
                if kind == "stick":
                    if item["stick"] == "left":
                        ci.axes["lx"], ci.axes["ly"] = item["x"], item["y"]
                    else:
                        ci.axes["rx"], ci.axes["ry"] = item["x"], item["y"]
                elif kind == "button":
                    (ci.buttons.add if item["pressed"] else ci.buttons.discard)(item["button"])
                    edged.add(item["button"])
                elif kind == "trigger":
                    ci.axes["lt" if item["trigger"] == "left" else "rt"] = item["value"]
            self._refresh(slot)  # one backend update per message (per batch, except repeated button edges)
            return slot

    def _stamp(self, sid: str) -> None:
        """Record activity. Strictly increasing per sid, so release_held's "has it changed since the
        sweep looked?" check works even with a coarse clock (Windows monotonic ticks are ~16 ms)."""
        t = time.monotonic()
        prev = self.last_seen.get(sid)
        if prev is not None and t <= prev:
            t = prev + 1e-6
        self.last_seen[sid] = t

    def touch(self, sid: str) -> None:
        if sid in self.last_seen:
            self._stamp(sid)

    def release_held(self, sid: str, seen: float | None = None) -> int | None:
        """Neutralize everything sid is holding (lease expiry). Returns the slot if anything changed.

        `seen`: the last_seen value the caller judged stale. Rechecked under the slot lock (where
        apply_input updates it), so an input that arrives after the sweep's check is never wiped.
        The sid is marked expired; its next message gets a `resync` request (see take_expired)."""
        slot = self.assign.get(sid)
        if slot is None or not self.holding(sid):
            return None
        with self.slot_locks[slot]:
            if self.assign.get(sid) != slot or sid not in self.inputs:
                return None
            if seen is not None and self.last_seen.get(sid) != seen:
                return None  # the phone spoke after the eligibility check: not silent any more
            if not self.holding(sid):
                return None
            self.inputs[sid] = ClientInput()
            self.expired.add(sid)
            self._refresh(slot)
        return slot

    def take_expired(self, sid: str) -> bool:
        """True (once) if sid's inputs were released by the lease since it last spoke."""
        if sid not in self.expired:
            return False
        with self.lock:
            if sid in self.expired:
                self.expired.discard(sid)
                return True
        return False

    def close_all(self) -> None:
        self.shutting_down = True  # before closing: a live phone must not re-create a pad
        for slot in self.slots:
            with self.slot_locks[slot]:
                self._close_pad(slot)


class LobbyFanout:
    """Throttled `controller_input` echo to the lobby so a slow TV/PC can never slow input handling.

    Leading edge: if a slot hasn't echoed for `interval`, the input is emitted immediately (no added
    delay for sparse events). Otherwise it is queued and flushed by one background thread at most
    `hz` times per second per slot: stick/trigger updates are latest-wins, buttons keep every edge
    in order.
    """

    def __init__(self, emit, hz: float = 60.0):
        self.emit = emit
        self.interval = 1.0 / hz
        self.lock = threading.Lock()
        self.last: dict[int, float] = {}
        self.pending: dict[int, dict] = {}
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None
        self._seq = 0

    def push(self, slot: int, clean: dict) -> None:
        now = time.monotonic()
        with self.lock:
            p = self.pending.get(slot)
            if p is None and now - self.last.get(slot, 0.0) >= self.interval:
                self.last[slot] = now
            else:
                if p is None:
                    p = self.pending[slot] = {}
                kind = clean["type"]
                if kind == "button":
                    self._seq += 1
                    key = ("button", self._seq)
                else:
                    key = (kind, clean.get("stick") or clean.get("trigger"))  # stick/trigger
                    p.pop(key, None)  # latest wins, and moves to the end
                p[key] = clean
                if self.thread is None:
                    self.thread = threading.Thread(target=self._run, name="owc-lobby-fanout", daemon=True)
                    self.thread.start()
                self.wake.set()
                return
        self.emit(slot, clean)

    def invalidate(self, slot: int) -> None:
        """Drop queued echoes for a slot that just emptied (no ghost activity in the lobby)."""
        with self.lock:
            self.pending.pop(slot, None)

    def _run(self) -> None:
        """Flush each slot when ITS OWN window has elapsed (one busy slot never flushes another early)."""
        while True:
            with self.lock:
                now = time.monotonic()
                ready = {slot: self.pending.pop(slot) for slot in list(self.pending)
                         if now - self.last.get(slot, 0.0) >= self.interval}
                for slot in ready:
                    self.last[slot] = now
                timeout = (min(self.last.get(slot, 0.0) for slot in self.pending) + self.interval - now
                           if self.pending else None)
                self.wake.clear()
            for slot, items in ready.items():
                for clean in items.values():
                    try:
                        self.emit(slot, clean)
                    except Exception as e:  # pragma: no cover
                        log.warning("  lobby echo failed: %r", e)
            if not ready:
                self.wake.wait(None if timeout is None else max(0.0, timeout))


# ---------------------------------------------------------------- serving
TLS_HANDSHAKE_TIMEOUT = 5.0  # s a new HTTPS connection may take to finish its TLS handshake


def make_wsgi_server(app, host: str, port: int, ssl_context=None):
    """Threaded werkzeug server tuned for game input.

    - Accepted sockets get TCP_NODELAY (Nagle + delayed ACKs can hold a ~60-byte button frame for
      tens of ms) and SO_KEEPALIVE (half-open phone sockets eventually die).
    - With TLS, the handshake runs in the per-connection thread with a timeout. werkzeug's default
      does it inside accept() on the single listener thread, so one silent TCP client blocked every
      new HTTPS connection.
    - The port is bound exclusively: no SO_REUSEADDR on Windows (there it would let a second
      instance share a busy port) and SO_EXCLUSIVEADDRUSE instead, so busy ports are detected.
    """
    import os
    import socket

    from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler, load_ssl_context

    class NoDelayHandler(WSGIRequestHandler):
        def setup(self):
            super().setup()
            for level, opt in ((socket.IPPROTO_TCP, getattr(socket, "TCP_NODELAY", None)),
                               (socket.SOL_SOCKET, getattr(socket, "SO_KEEPALIVE", None))):
                if opt is None:
                    continue
                try:
                    self.connection.setsockopt(level, opt, 1)
                except (OSError, AttributeError):  # pragma: no cover - exotic sockets
                    pass

        def log_request(self, *args, **kwargs):  # werkzeug access log is noise at 100+ msgs/s
            if log.isEnabledFor(logging.DEBUG):
                super().log_request(*args, **kwargs)

    bind_errors: list[OSError] = []

    class Server(ThreadedWSGIServer):
        allow_reuse_address = os.name != "nt"

        def server_bind(self):
            try:
                if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # pragma: no cover
                    self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                super().server_bind()
            except OSError as e:
                bind_errors.append(e)
                raise

        def finish_request(self, request, client_address):
            if self.ssl_context is not None:  # per-connection thread: a stalled handshake hurts no one
                try:
                    request.settimeout(TLS_HANDSHAKE_TIMEOUT)
                    request.do_handshake()
                    request.settimeout(None)
                except (OSError, ValueError):
                    return  # timed out / not TLS / client went away; shutdown_request closes it
            super().finish_request(request, client_address)

    try:
        srv = Server(host, port, app, NoDelayHandler)
    except SystemExit:  # werkzeug turns every bind error into exit(1): re-raise the real OSError
        if bind_errors:
            raise bind_errors[-1] from None
        raise
    if ssl_context is not None:
        if isinstance(ssl_context, tuple):
            try:
                ssl_context = load_ssl_context(*ssl_context)
            except BaseException:
                srv.server_close()
                raise
        srv.socket = ssl_context.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
        srv.ssl_context = ssl_context
    return srv


def serve(app, socketio=None, *, host: str = "0.0.0.0", port: int = 5000, ssl_context=None,
          switch_interval: float | None = None, server=None) -> None:
    """Run the app until interrupted (the production entry point; owc.cli and bench use it).

    `switch_interval`: CPython's GIL hand-off interval (default 5 ms). With one thread per phone
    connection a ready thread can wait a full interval for the GIL, but measured 1 ms made the
    32-phone tail worse (more GIL thrash), so the default leaves CPython alone.
    """
    if switch_interval:
        sys.setswitchinterval(switch_interval)
    (server or make_wsgi_server(app, host, port, ssl_context)).serve_forever()


# ---------------------------------------------------------------- app factory
PING_INTERVAL = 2.0  # Engine.IO heartbeat (s); the phone's socket.io client answers automatically
PING_TIMEOUT = 3.0
INPUT_LEASE = 1.5  # s without any message AND an overdue heartbeat -> release held inputs
PONG_GRACE = 1.0  # s a heartbeat may stay unanswered before the connection counts as stalled


def create_app(backend: Backend | None = None, *, port: int = 5000, https: bool = False,
               public_ip: str | None = None, join_url: str | None = None,
               fallback_url: str | None = None, tls_mode: str | None = None,
               input_lease: float | None = INPUT_LEASE, max_players: int = MAX_PLAYERS,
               pc_controllers: int | None = None, host_detector=None,
               host_poll: float | None = HOST_POLL_INTERVAL) -> tuple[Flask, SocketIO]:
    """Build the app. `join_url`/`fallback_url`/`tls_mode` come from net.plan_tls (see cli).

    `max_players`: phone slots (1..8). `pc_controllers`: fixed number of controllers attached to the
    host PC (overrides detection). `host_detector`: () -> list of names of host-attached controllers
    that are not ours (default: backends.make_host_detector). It runs every `host_poll` s on a daemon
    thread started with the first connection, never on the input path; None/0 disables polling.

    `input_lease`: silent-network-loss protection. A phone that holds a button/stick and then
    vanishes (Wi-Fi drop, phone locked) would otherwise keep it held until Engine.IO notices
    (~ping_interval + ping_timeout). Held inputs are released when the phone has sent nothing for
    `input_lease` s AND has left an Engine.IO heartbeat unanswered for PONG_GRACE s, so a healthy
    phone that simply holds a button still (and sends nothing) is never released. None disables it.
    """
    base = resource_dir()
    app = Flask(__name__, template_folder=os.path.join(base, "templates"),
                static_folder=os.path.join(base, "static"))
    app.config["OWC"] = {"port": port, "https": https, "public_ip": public_ip, "join_url": join_url,
                         "fallback_url": fallback_url, "tls_mode": tls_mode or ("selfsigned" if https else "http")}
    # async_handlers=False: run each event inline on its connection's reader thread. The default
    # (True) spawns a new thread per message -> thread churn, lock convoys and press/release reordering.
    # ping_interval/timeout: a dead phone is detected in <= ~5 s instead of the 25+20 s default.
    socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*", async_handlers=False,
                        ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT)

    backend = backend or DemoBackend()
    players: set[str] = set()
    lobbies: set[str] = set()

    def emit_rumble(slot: int, large: float, small: float) -> None:
        payload = {"controller": slot, "large": round(max(0.0, min(1.0, large)), 3),
                   "small": round(max(0.0, min(1.0, small)), 3)}
        # Called from the driver's notification thread: snapshot without taking the hub lock.
        sids = hub.clients_on(slot)
        for sid in sids:
            socketio.emit("rumble", payload, to=sid)

    fanout = LobbyFanout(lambda slot, clean: socketio.emit("controller_input", {"controller": slot, "input": clean},
                                                           to="lobby"))
    hub = ControllerHub(backend, on_rumble=emit_rumble, on_slot_empty=fanout.invalidate, max_players=max_players)
    app.extensions["owc_lobby_fanout"] = fanout
    app.extensions["owc_hub"] = hub
    app.extensions["owc_backend"] = backend

    def base_url() -> str:
        """Best URL for phones (the one in the QR code)."""
        cfg = app.config["OWC"]
        if cfg["join_url"]:
            return cfg["join_url"]
        scheme = "https" if cfg["https"] else "http"
        return f"{scheme}://{cfg['public_ip'] or get_local_ip()}:{cfg['port']}"

    def connection_info() -> dict:
        cfg = app.config["OWC"]
        join = base_url()
        return {
            "join_url": join,
            "fallback_url": cfg["fallback_url"],
            "tls_mode": cfg["tls_mode"],
            "secure_join": join.startswith("https://"),
        }

    @app.context_processor
    def inject_connection_info():
        # Available in every template: join_url, fallback_url, tls_mode, secure_join, version, backend.
        return {**connection_info(), "version": __version__, "backend": backend.name}

    app.extensions["owc_base_url"] = base_url

    def qr_png(url: str):
        import qrcode

        buf = BytesIO()
        qrcode.make(url).save(buf, format="PNG")
        buf.seek(0)
        resp = send_file(buf, mimetype="image/png")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ------------------------------------------------------------ host info (PC controllers, pad types)
    if host_detector is None and pc_controllers is None:
        host_detector = make_host_detector(backend)
    if pc_controllers is not None:
        pc_controllers = clamp_pc(pc_controllers)
    host = {"names": ["PC controller"] * pc_controllers if pc_controllers is not None else [],
            "sent": None}
    host_lock = threading.Lock()
    emit_lock = threading.Lock()  # host_info: compare + store + emit as one step (emit only queues)
    hub.pc_count = lambda: len(host["names"])

    def poll_host() -> bool:
        """Re-detect host-attached controllers. Returns True if the list changed."""
        if pc_controllers is not None or host_detector is None:
            return False
        try:
            names = [str(n) for n in host_detector()][:MAX_PC_CONTROLLERS]
        except Exception as e:
            log.debug("  host controller detection failed: %r", e)
            return False
        with host_lock:
            changed = names != host["names"]
            host["names"] = names
        if changed:
            log.info("  controllers attached to this PC: %d", len(names))
        return changed

    def host_info() -> dict:
        names = list(host["names"])
        return {"players_max": hub.max_players, "pc_controllers": len(names),
                "pc_controller_names": names, "pad_types": hub.pad_types(), "display": hub.displays()}

    def emit_host_info(force_to: str | None = None) -> None:
        """Send host_info to `force_to`, and to everyone if it changed since the last broadcast.
        Serialized, so two threads can never deliver their payloads in the opposite order."""
        with emit_lock:
            info = host_info()
            changed = info != host["sent"]
            host["sent"] = info
            if changed:
                socketio.emit("host_info", info)
            elif force_to is not None:
                socketio.emit("host_info", info, to=force_to)

    app.extensions["owc_poll_host"] = lambda: (poll_host(), emit_host_info())
    poller: list = []

    def start_host_poller() -> None:
        if poller or not host_poll or pc_controllers is not None or host_detector is None:
            return
        with host_lock:
            if poller:
                return

            def loop():
                while True:
                    time.sleep(host_poll)
                    try:
                        poll_host()
                        emit_host_info()  # also catches pad changes made outside connect/select
                    except Exception as e:  # pragma: no cover
                        log.warning("  host poll failed: %r", e)

            poller.append(threading.Thread(target=loop, name="owc-host-poll", daemon=True))
            poller[0].start()

    def broadcast_status() -> None:
        socketio.emit("controller_status", hub.status())
        socketio.emit("client_count", len(players))
        emit_host_info()

    # ------------------------------------------------------------ routes
    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/manifest.json")
    def manifest():
        return send_from_directory(app.static_folder, "manifest.json", mimetype="application/manifest+json")

    @app.route("/sw.js")
    def service_worker():
        resp = send_from_directory(app.static_folder, "sw.js", mimetype="application/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/status")
    def status():
        return jsonify({
            "running": True,
            "version": __version__,
            "backend": backend.name,
            "controller_connected": bool(hub.pads),
            "controllers": hub.status(),
            "clients": len(players),
            **host_info(),
            **connection_info(),
        })

    @app.route("/offline")
    def offline():
        return render_template("offline.html")

    @app.route("/shutdown", methods=["POST"])
    def shutdown():
        if request.remote_addr not in ("127.0.0.1", "::1"):
            return jsonify({"error": "Shutdown only allowed from localhost"}), 403
        hub.close_all()

        def stop():
            time.sleep(0.5)
            os._exit(0)

        threading.Thread(target=stop, daemon=True).start()
        return jsonify({"message": "Server shutting down..."})

    def page_context() -> dict:
        return {
            "server_url": base_url(),
            "local_ip": app.config["OWC"]["public_ip"] or get_local_ip(),
            "mkcert_available": get_mkcert_ca_path() is not None,
            "client_count": len(players),
        }

    @app.route("/lobby")
    def lobby():
        return render_template("lobby.html", **page_context())

    @app.route("/lobby/qr-join.png")
    def lobby_qr_join():
        return qr_png(base_url())

    @app.route("/lobby/qr-fallback.png")
    def lobby_qr_fallback():
        fallback = app.config["OWC"]["fallback_url"]
        if not fallback:
            return jsonify({"error": "no fallback URL (already serving plain HTTP)"}), 404
        return qr_png(fallback)

    @app.route("/lobby/qr-cert.png")
    def lobby_qr_cert():
        return qr_png(base_url() + "/setup")

    @app.route("/setup")
    def setup():
        return render_template("setup.html", **page_context())

    @app.route("/setup/ca.pem")
    def setup_ca():
        ca = get_mkcert_ca_path()
        if ca:
            return send_file(ca, as_attachment=True, download_name="rootCA.pem",
                             mimetype="application/x-x509-ca-cert")
        return jsonify({"error": "mkcert not installed or CA not found"}), 404

    # ------------------------------------------------------------ socket.io
    raw = socketio.server  # the underlying python-socketio Server

    def _heartbeat_overdue(sid: str, now_wall: float) -> bool:
        """True if the Engine.IO socket is gone or has left a heartbeat unanswered > PONG_GRACE."""
        try:
            eio_sid = raw.manager.eio_sid_from_sid(sid, "/")
            sock = raw.eio.sockets.get(eio_sid) if eio_sid else None
        except Exception:
            sock = None
        if sock is None:
            return True
        last_ping = getattr(sock, "last_ping", None)
        return bool(sock.closed or (last_ping and now_wall - last_ping > PONG_GRACE))

    def sweep_leases(now: float | None = None, overdue=_heartbeat_overdue) -> list[str]:
        """Release held inputs of phones that went silent. Returns the released sids."""
        if not input_lease:
            return []
        now = time.monotonic() if now is None else now
        now_wall = time.time()
        by_slot: dict[int, list] = {}
        for sid, seen in list(hub.last_seen.items()):
            if now - seen > input_lease and hub.holding(sid) and overdue(sid, now_wall):
                slot = hub.assign.get(sid)
                if slot is not None:
                    by_slot.setdefault(slot, []).append((sid, seen))
        released: list[str] = []

        def release(items) -> None:
            for sid, seen in items:
                slot = hub.release_held(sid, seen)
                if slot is not None:
                    released.append(sid)
                    log.info("  phone %s... went silent -> released its inputs on player %d", sid[:6], slot)

        # One worker per slot: a slow driver call on one pad never delays another pad's release.
        groups = list(by_slot.values())
        workers = [threading.Thread(target=release, args=(g,), daemon=True) for g in groups[1:]]
        for w in workers:
            w.start()
        if groups:
            release(groups[0])
        for w in workers:
            w.join()
        return released

    app.extensions["owc_sweep_leases"] = sweep_leases
    sweeper: list = []

    def start_sweeper() -> None:
        if sweeper or not input_lease:
            return

        def loop():
            while True:
                time.sleep(0.25)
                try:
                    sweep_leases()
                except Exception as e:  # pragma: no cover
                    log.warning("  lease sweep failed: %r", e)

        sweeper.append(threading.Thread(target=loop, name="owc-input-lease", daemon=True))
        sweeper[0].start()

    @socketio.on("connect")
    def on_connect(auth=None):
        """Phones may send auth {device: <stable per-device id>, slot: <last slot>} to get their
        own pad back after a reconnect; otherwise (or if that slot is now someone else's) they are
        auto-assigned the least-used slot."""
        sid = request.sid
        socketio.emit("server_info", {"version": __version__, "backend": backend.name,
                                      "players_max": hub.max_players}, to=sid)
        if not poller and host["sent"] is None:
            poll_host()  # first connection: detect before the first host_info
        start_host_poller()
        if request.args.get("type") == "lobby":
            lobbies.add(sid)
            emit_host_info(force_to=sid)
            return
        emit_host_info(force_to=sid)
        players.add(sid)
        start_sweeper()
        device = auth.get("device") if isinstance(auth, dict) else None
        if not (isinstance(device, str) and 0 < len(device) <= 64):
            device = None
        wanted = parse_slot(auth.get("slot"), hub.max_players) if isinstance(auth, dict) else None
        stale = hub.bind_device(sid, device)
        replaced = None
        if stale is not None:  # same phone reconnected before its old socket timed out
            players.discard(stale)
            # Take over the old socket's slot in place: the pad stays plugged in (no hot-unplug).
            replaced = hub.replace_client(stale, sid)
            if replaced is None:
                hub.remove_client(stale)
            try:
                raw.disconnect(stale)
            except Exception:
                pass
        if replaced is not None:
            slot, ok = replaced, True
        else:
            slot, ok = hub.assign_client(sid, None, device=device, wanted=wanted, ignore=stale)
        if sid not in players:  # dropped (disconnect / same device again) while the pad was created
            hub.remove_client(sid)
            broadcast_status()
            return
        reply = {"controller": slot, "success": ok, "auto_assigned": True, "backend": backend.name,
                 "pad_type": hub.pad_type(slot), "display": hub.display.get(slot)}
        if not ok:
            reply["error"] = hub.errors.get(slot, "")
        socketio.emit("controller_assigned", reply, to=sid)
        broadcast_status()
        log.info("  phone %s... joined as player %d", sid[:6], slot)

    @socketio.on("disconnect")
    def on_disconnect(*_args):
        sid = request.sid
        lobbies.discard(sid)
        if sid not in players:
            return
        players.discard(sid)
        hub.remove_client(sid)
        broadcast_status()
        log.info("  phone %s... left", sid[:6])

    @socketio.on("join_lobby")
    def on_join_lobby(*_args):
        join_room("lobby")
        socketio.emit("controller_status", hub.status(), to=request.sid)
        socketio.emit("client_count", len(players), to=request.sid)
        emit_host_info(force_to=request.sid)

    @socketio.on("select_controller")
    def on_select(data=None):
        sid = request.sid
        if sid not in players:
            return
        slot = parse_slot(data, hub.max_players)
        if slot is None:  # invalid request: keep the current slot and tell the client
            current = hub.assign.get(sid)
            socketio.emit("controller_assigned", {
                "controller": current, "success": False, "backend": backend.name,
                "pad_type": hub.pad_type(current), "display": hub.display.get(current),
                "error": f"invalid controller number (expected 1-{hub.max_players})",
            }, to=sid)
            return
        slot, ok = hub.assign_client(sid, slot)
        if sid not in players:  # disconnected while the pad was being created
            hub.remove_client(sid)
            broadcast_status()
            return
        reply = {"controller": slot, "success": ok, "backend": backend.name, "pad_type": hub.pad_type(slot),
                 "display": hub.display.get(slot)}
        if not ok:
            reply["error"] = hub.errors.get(slot, "")
        socketio.emit("controller_assigned", reply, to=sid)
        broadcast_status()

    # Hot path: `input` and `ping` are registered on the underlying python-socketio server, not via
    # Flask-SocketIO. Flask-SocketIO builds a full Flask request context (URL routing, etc.) for every
    # event, which was ~45% of server CPU under load (see docs/performance.md).

    def on_input(sid, data=None):
        try:
            if sid not in players:
                return
            clean = sanitize_input(data)
            if clean is None:
                return
            slot = hub.apply_input(sid, clean)
            if hub.expired and hub.take_expired(sid):
                socketio.emit("resync", to=sid)
            if slot is not None and lobbies:
                for item in clean["inputs"] if clean["type"] == "batch" else (clean,):
                    fanout.push(slot, item)
        except Exception as e:  # never let a bad payload kill the connection's reader thread
            log.warning("  input handler error: %r", e)

    def on_ping(sid, *_args):
        hub.touch(sid)
        if hub.expired and hub.take_expired(sid):
            socketio.emit("resync", to=sid)
        return {"t": int(time.time() * 1000)}

    raw.on("input", on_input)
    raw.on("ping", on_ping)

    @socketio.on_error_default
    def on_error(e):  # never let a bad payload kill the connection handler
        log.warning("  socket handler error: %r", e)

    return app, socketio
