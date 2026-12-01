"""Regression tests for the reviewed robustness/latency fixes (see .owc-review-findings.md)."""

import os
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from owc.backends import BackendError, DemoBackend, DemoPad, PadState, UinputPad
from owc.server import MAX_BATCH, ControllerHub, LobbyFanout, create_app, sanitize_input


@pytest.fixture
def env():
    backend = DemoBackend()
    app, sio = create_app(backend, port=5000, https=False, public_ip="10.0.0.2")
    app.config["TESTING"] = True
    clients = []

    def connect(auth=None, **query):
        qs = "&".join(f"{k}={v}" for k, v in query.items())
        c = sio.test_client(app, query_string=qs or None, auth=auth)
        clients.append(c)
        return c

    yield app, sio, backend, connect
    for c in clients:
        if c.is_connected():
            c.disconnect()


def assigned(client):
    msgs = [r["args"][0] for r in client.get_received() if r["name"] == "controller_assigned"]
    return msgs[-1] if msgs else None


# ------------------------------------------------------------------ 1. batch input
def test_batch_sanitize_caps_and_validates():
    items = [{"type": "stick", "stick": "left", "x": 0.5, "y": 0}] * (MAX_BATCH + 10)
    out = sanitize_input({"type": "batch", "inputs": items})
    assert out["type"] == "batch" and len(out["inputs"]) == MAX_BATCH
    out = sanitize_input({"type": "batch", "inputs": [
        {"type": "trigger", "trigger": "right", "value": 2}, {"type": "batch", "inputs": []}, "junk",
        {"type": "button", "button": "A", "pressed": True}]})
    assert out["inputs"] == [{"type": "trigger", "trigger": "right", "value": 1.0},
                             {"type": "button", "button": "a", "pressed": True}]
    for bad in ({"type": "batch"}, {"type": "batch", "inputs": "x"}, {"type": "batch", "inputs": [1, None]}):
        assert sanitize_input(bad) is None


def test_batch_applies_all_controls_with_one_backend_update(env):
    app, sio, backend, connect = env
    c = connect()
    pad = backend.pads[1]
    before = len(pad.history)
    c.emit("input", {"type": "batch", "inputs": [
        {"type": "stick", "stick": "left", "x": -1, "y": 0.5},
        {"type": "stick", "stick": "right", "x": 0.25, "y": -1},
        {"type": "trigger", "trigger": "left", "value": 0.75},
        {"type": "button", "button": "x", "pressed": True},
    ]})
    assert len(pad.history) == before + 1
    s = pad.state
    assert (s.lx, s.ly, s.rx, s.ry, s.lt) == (-1.0, 0.5, 0.25, -1.0, 0.75) and s.buttons == {"x"}


def test_unchanged_state_skips_driver_call(env):
    app, sio, backend, connect = env
    c = connect()
    c.emit("input", {"type": "stick", "x": 0.5, "y": 0})
    n = len(backend.pads[1].history)
    c.emit("input", {"type": "stick", "x": 0.5, "y": 0})
    c.emit("input", {"type": "button", "button": "a", "pressed": False})  # already released
    assert len(backend.pads[1].history) == n


# ------------------------------------------------------------------ 2. silent network loss -> lease
def test_lease_releases_held_inputs_of_silent_phone(env):
    app, sio, backend, connect = env
    c = connect()
    c.emit("input", {"type": "button", "button": "a", "pressed": True})
    c.emit("input", {"type": "trigger", "trigger": "right", "value": 1})
    hub = app.extensions["owc_hub"]
    sweep = app.extensions["owc_sweep_leases"]
    sid = next(iter(hub.assign))
    # healthy phone that just holds still (heartbeat answered) is never released
    assert sweep(now=time.monotonic() + 60, overdue=lambda *_: False) == []
    assert backend.pads[1].state.buttons == {"a"}
    # recent activity -> not released even if a heartbeat is late
    assert sweep(overdue=lambda *_: True) == []
    # silent + heartbeat overdue -> released
    assert sweep(now=time.monotonic() + 60, overdue=lambda *_: True) == [sid]
    s = backend.pads[1].state
    assert s.buttons == frozenset() and s.rt == 0.0
    # the phone comes back: its next input applies normally
    c.emit("input", {"type": "button", "button": "b", "pressed": True})
    assert backend.pads[1].state.buttons == {"b"}


def test_engineio_heartbeat_is_short():
    app, sio = create_app(DemoBackend())
    assert sio.server.eio.ping_interval <= 5 and sio.server.eio.ping_timeout <= 5


# ------------------------------------------------------------------ 3. slot switch rollback / locking
class FlakyBackend(DemoBackend):
    def __init__(self, fail=(), slow=None, delay=0.0):
        super().__init__()
        self.fail, self.slow, self.delay = set(fail), slow, delay

    def open(self, slot, on_rumble=None):
        if slot == self.slow:
            time.sleep(self.delay)
        if slot in self.fail:
            raise BackendError(f"slot {slot} broken")
        return super().open(slot, on_rumble)


def test_failed_slot_switch_keeps_working_pad():
    backend = FlakyBackend(fail={2})
    app, sio = create_app(backend)
    hub = app.extensions["owc_hub"]
    c = sio.test_client(app)
    c.emit("input", {"type": "button", "button": "a", "pressed": True})
    c.get_received()
    c.emit("select_controller", {"controller": 2})
    reply = assigned(c)
    assert reply["success"] is False and "broken" in reply["error"]
    assert hub.status() == {"1": 1, "2": 0, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}
    assert 1 in hub.pads and 2 not in hub.pads
    c.emit("input", {"type": "button", "button": "b", "pressed": True})
    assert backend.pads[1].state.buttons == {"a", "b"}  # old pad still live and receiving
    c.disconnect()


def test_driver_io_does_not_hold_global_lock():
    backend = FlakyBackend(slow=3, delay=0.4)
    hub = ControllerHub(backend)
    hub.assign_client("p1", 1)
    t = threading.Thread(target=hub.assign_client, args=("slow", 3))
    t.start()
    time.sleep(0.05)
    t0 = time.monotonic()
    hub.assign_client("p2", 1)  # unrelated slot: must not wait for slot 3's driver
    hub.apply_input("p1", {"type": "button", "button": "a", "pressed": True})
    hub.remove_client("p2")
    assert time.monotonic() - t0 < 0.2
    t.join()
    assert hub.assign["slow"] == 3


# ------------------------------------------------------------------ 4. device id reclaim
def test_reconnect_reclaims_own_slot_and_drops_stale_socket(env):
    app, sio, backend, connect = env
    hub = app.extensions["owc_hub"]
    a = connect(auth={"device": "phone-a"})
    connect(auth={"device": "phone-b"})
    assert assigned(a)["controller"] == 1
    a.emit("input", {"type": "button", "button": "a", "pressed": True})
    # phone A reconnects before its old socket timed out
    a2 = connect(auth={"device": "phone-a", "slot": 1})
    assert assigned(a2)["controller"] == 1
    assert hub.status() == {"1": 1, "2": 1, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}
    assert backend.pads[1].state.buttons == frozenset()  # stale socket's held input released


def test_reconnect_never_silently_shares_someone_elses_pad(env):
    app, sio, backend, connect = env
    hub = app.extensions["owc_hub"]
    a = connect(auth={"device": "phone-a"})
    connect(auth={"device": "phone-b"})
    a.disconnect()
    c = connect(auth={"device": "phone-c"})  # takes the free slot 1
    assert assigned(c)["controller"] == 1
    a2 = connect(auth={"device": "phone-a", "slot": 1})
    assert assigned(a2)["controller"] == 3
    assert hub.status() == {"1": 1, "2": 1, "3": 1, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}


def test_bad_auth_is_ignored(env):
    app, sio, backend, connect = env
    for auth in ({"device": 5, "slot": "x"}, {"device": "x" * 500}, "junk"):
        c = connect(auth=auth)
        assert assigned(c)["success"] is True


# ------------------------------------------------------------------ 8. lobby fan-out invalidation
def test_fanout_invalidate_drops_queued_echoes():
    sent = []
    f = LobbyFanout(lambda slot, clean: sent.append((slot, clean)), hz=20)
    f.push(1, {"type": "stick", "stick": "left", "x": 0.1, "y": 0})  # leading edge: immediate
    f.push(1, {"type": "stick", "stick": "left", "x": 0.2, "y": 0})  # queued
    f.push(2, {"type": "button", "button": "a", "pressed": True})  # immediate (other slot)
    f.invalidate(1)
    time.sleep(0.15)
    assert [s for s, _ in sent] == [1, 2]


def test_fanout_coalesces_axes_keeps_buttons():
    sent = []
    f = LobbyFanout(lambda slot, clean: sent.append(clean), hz=20)
    f.push(1, {"type": "stick", "stick": "left", "x": 0.0, "y": 0})
    for x in (0.1, 0.2, 0.3):
        f.push(1, {"type": "stick", "stick": "left", "x": x, "y": 0})
    f.push(1, {"type": "button", "button": "a", "pressed": True})
    f.push(1, {"type": "button", "button": "a", "pressed": False})
    time.sleep(0.15)
    assert [m.get("x", m.get("pressed")) for m in sent] == [0.0, 0.3, True, False]


def test_slot_emptying_invalidates_lobby_queue(env):
    app, sio, backend, connect = env
    fanout = app.extensions["owc_lobby_fanout"]
    lobby = connect(type="lobby")
    lobby.emit("join_lobby")
    c = connect()
    c.emit("input", {"type": "stick", "x": 0.1, "y": 0})
    c.emit("input", {"type": "stick", "x": 0.9, "y": 0})  # queued behind the throttle
    c.disconnect()
    assert 1 not in fanout.pending


# ------------------------------------------------------------------ 7. uinput writes only changes
def make_uinput_pad():
    e = SimpleNamespace(EV_KEY=1, EV_ABS=3, BTN_SOUTH=304, BTN_EAST=305, BTN_NORTH=307, BTN_WEST=308,
                        BTN_START=315, BTN_SELECT=314, BTN_MODE=316, BTN_TL=310, BTN_TR=311,
                        BTN_THUMBL=317, BTN_THUMBR=318, ABS_X=0, ABS_Y=1, ABS_RX=3, ABS_RY=4,
                        ABS_Z=2, ABS_RZ=5, ABS_HAT0X=16, ABS_HAT0Y=17)
    pad = UinputPad.__new__(UinputPad)
    pad.e = e
    pad.map = {"a": e.BTN_SOUTH, "b": e.BTN_EAST, "x": e.BTN_NORTH, "y": e.BTN_WEST, "start": e.BTN_START,
               "back": e.BTN_SELECT, "guide": e.BTN_MODE, "lb": e.BTN_TL, "rb": e.BTN_TR,
               "ls": e.BTN_THUMBL, "rs": e.BTN_THUMBR}
    pad.last = {}
    writes = []
    pad.dev = SimpleNamespace(write=lambda *ev: writes.append(ev), syn=lambda: writes.append("SYN"))
    return pad, writes


def test_uinput_writes_only_changed_events():
    pad, writes = make_uinput_pad()
    pad.apply(PadState(lx=0.5))
    assert writes == [(3, 0, 16384), "SYN"]
    writes.clear()
    pad.apply(PadState(lx=0.5))
    assert writes == []  # nothing changed -> no syscalls at all
    pad.apply(PadState(lx=0.5, buttons=frozenset({"a", "up"})))
    assert writes == [(1, 304, 1), (3, 17, -1), "SYN"]


# ------------------------------------------------------------------ 6. port pair + cert cache
def test_port_pair_collision_moves_to_next_pair():
    from owc.cli import bind_port_pair

    app, _ = create_app(DemoBackend())
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy = blocker.getsockname()[1]
    try:
        port, main_srv, fb_srv = bind_port_pair(app, "127.0.0.1", busy - 1, pair=True)
        try:
            assert port not in (busy - 1, busy) and port + 1 != busy
            assert fb_srv is not None and fb_srv.server_address[1] == port + 1
        finally:
            main_srv.server_close()
            fb_srv.server_close()
    finally:
        blocker.close()


def test_cert_cache_partial_refresh_is_never_reported_usable(tmp_path):
    from owc import net
    from tests.test_tls import failing_fetch, make_pair

    good, other = make_pair(), make_pair()
    d = tmp_path / "c"
    d.mkdir()
    # a refresh that died between the two renames: new cert, old key
    (d / "server.pem").write_bytes(other[0])
    (d / "server.key").write_bytes(good[1])
    ctx, msg = net.fetch_localip_cert(str(d), fetch=failing_fetch)
    assert ctx is None


def test_cert_cache_refresh_writes_matching_pair(tmp_path):
    from owc import net
    from tests.test_tls import make_pair

    old = make_pair(days=5)  # < 15 days -> refresh
    new = make_pair()
    d = tmp_path / "c"
    d.mkdir()
    (d / "server.pem").write_bytes(old[0])
    (d / "server.key").write_bytes(old[1])

    def fetch(url, timeout):
        return new[0] if url.endswith(".pem") else new[1]

    ctx, _ = net.fetch_localip_cert(str(d), fetch=fetch)
    assert ctx is not None
    assert (d / "server.pem").read_bytes() == new[0] and (d / "server.key").read_bytes() == new[1]
    assert not [p for p in os.listdir(d) if p.endswith(".tmp")]

    def mismatched(url, timeout):
        return new[0] if url.endswith(".pem") else old[1]

    (d / "server.pem").write_bytes(old[0])
    (d / "server.key").write_bytes(old[1])
    ctx, _ = net.fetch_localip_cert(str(d), fetch=mismatched)
    # rejected download leaves the old (still valid) pair intact and matching
    assert (d / "server.pem").read_bytes() == old[0] and (d / "server.key").read_bytes() == old[1]


def test_demo_pad_history_is_bounded():
    pad = DemoPad(1)
    for i in range(200):
        pad.apply(PadState(lx=i / 200))
    assert len(pad.history) <= 50
