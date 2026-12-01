"""v2.1.0 review fixes: moving between slots keeps Xbox pads on XInput, server-side player numbers,
PC-controller counting (forced xbox, locking, Steam twins, clamping), host_info ordering and
env-var validation. No Windows here: vgamepad and XInput are faked (see test_v21)."""

import sys
import threading
import time
import types

import pytest

from owc import backends
from owc.backends import BackendError, DemoBackend, VigemBackend, make_host_detector
from owc.cli import build_parser
from owc.server import ControllerHub, create_app
from tests.test_v21 import FakeVG, _x360_unplug, make_vigem, received  # noqa: F401 - autouse fixture


def types_by_slot(hub):
    return {n: hub.pad_type(n) for n in hub.slots if hub.pad_type(n)}


class IndexedXInput:
    """Fake XInput that hands out user indexes like Windows: a new pad takes the lowest free index
    (none if all 4 are taken) and keeps it until it is unplugged; the others never move."""

    def __init__(self, vg: FakeVG, real=()):
        self.vg = vg
        self.real = set(real)
        self.ours: dict[int, int] = {}  # id(target) -> index

    def plug_real(self) -> int:
        i = self._free()
        assert i is not None
        self.real.add(i)
        return i

    def _free(self):
        used = self.real | set(self.ours.values())
        return next((i for i in range(4) if i not in used), None)

    def __call__(self) -> frozenset:
        live = {id(t) for t in self.vg.live_x360}
        self.ours = {k: v for k, v in self.ours.items() if k in live}
        for t in self.vg.live_x360:
            if id(t) not in self.ours:
                i = self._free()
                if i is not None:
                    self.ours[id(t)] = i
                else:
                    self.ours.setdefault(id(t), None)
        return frozenset(self.real | {v for v in self.ours.values() if v is not None})


def make_indexed(real=(), pad_type="auto"):
    vg = FakeVG()
    xi = IndexedXInput(vg, real)
    backend = VigemBackend(pad_type, vg=vg, xinput_probe=xi, sleep=lambda s: None)
    return backend, vg, xi


# ---------------------------------------------------------------- 1. moving between slots
def test_three_real_pads_phone_moves_slot_keeps_xbox():
    backend, vg, state = make_vigem(real=3)
    hub = ControllerHub(backend)
    for i in range(3):
        hub.assign_client(f"p{i}")
    assert types_by_slot(hub) == {1: "xbox", 2: "ds4", 3: "ds4"}
    assert hub.assign_client("p0", 4) == (4, True)
    assert types_by_slot(hub) == {2: "ds4", 3: "ds4", 4: "xbox"}
    assert len(vg.live_x360) == 1 and backend.own_xinput_pads() == 1


def test_four_phones_slot_four_moves_to_five_stays_xbox():
    backend, vg, _ = make_vigem(real=0)
    hub = ControllerHub(backend)
    for i in range(4):
        hub.assign_client(f"p{i}")
    hub.assign_client("p3", 5)
    assert types_by_slot(hub) == {1: "xbox", 2: "xbox", 3: "xbox", 5: "xbox"}


def test_move_to_shared_slot_and_from_shared_slot():
    backend, vg, _ = make_vigem(real=3)
    hub = ControllerHub(backend)
    hub.assign_client("a")
    hub.assign_client("b", 1)  # two phones share the Xbox pad on slot 1
    hub.assign_client("a", 2)  # the pad stays (b is still on it): the new one is a DS4
    assert types_by_slot(hub) == {1: "xbox", 2: "ds4"}
    assert hub.clients_on(1) == ["b"] and hub.clients_on(2) == ["a"]


def test_failed_move_puts_the_phone_back_on_an_xbox_pad():
    backend, vg, _ = make_vigem(real=3)
    hub = ControllerHub(backend)
    hub.assign_client("a")
    real_open = backend.open
    calls = []

    def flaky(slot, on_rumble=None):
        calls.append(slot)
        if slot == 2:
            raise BackendError("driver hiccup")
        return real_open(slot, on_rumble)

    backend.open = flaky
    assert hub.assign_client("a", 2) == (2, False)
    assert hub.assign.get("a") == 1 and hub.clients_on(1) == ["a"]
    assert types_by_slot(hub) == {1: "xbox"}
    assert calls == [2, 1]


def test_mover_disconnecting_during_move_leaves_nothing_behind():
    backend, vg, _ = make_vigem(real=0)
    hub = ControllerHub(backend)
    hub.assign_client("a")
    real_open = backend.open

    def open_then_leave(slot, on_rumble=None):
        pad = real_open(slot, on_rumble)
        hub.remove_client("a")
        return pad

    backend.open = open_then_leave
    assert hub.assign_client("a", 3)[1] is False
    assert hub.pads == {} and not vg.live_x360 and hub.display == {}


def test_reviewer_repro_switch_slot_on_three_real_pads():
    backend, vg, state = make_vigem(real=3)
    hub = ControllerHub(backend)
    hub.assign_client("phone")
    assert hub.pad_type(1) == "xbox"
    assert hub.assign_client("phone", 2) == (2, True)
    assert hub.pad_type(2) == "xbox" and min(4, 3 + len(vg.live_x360)) == 4


# ---------------------------------------------------------------- 2. server-side player numbers
def test_display_follows_xinput_index_on_windows():
    backend, vg, xi = make_indexed(real={0, 1, 2})
    hub = ControllerHub(backend, pc_count=lambda: 3)
    for i in range(3):
        hub.assign_client(f"p{i}")
    assert hub.pads[1].xinput_index == 3
    assert hub.displays() == {"1": 4, "2": 5, "3": 6, **{str(n): None for n in range(4, 9)}}


def test_display_phones_first_then_real_pad():
    """Phones take XInput 0..2 first; a real pad turned on later is player 4 in the game, not 1."""
    backend, vg, xi = make_indexed()
    pc = {"n": 0}
    hub = ControllerHub(backend, pc_count=lambda: pc["n"])
    for i in range(3):
        hub.assign_client(f"p{i}")
    assert [hub.display[n] for n in (1, 2, 3)] == [1, 2, 3]
    assert xi.plug_real() == 3
    pc["n"] = 1
    assert len(make_host_detector_win(backend)()) == 1
    assert [hub.display[n] for n in (1, 2, 3)] == [1, 2, 3]
    hub.assign_client("p3")  # 4th phone: XInput is full -> DS4, numbered after everyone
    assert hub.pad_type(4) == "ds4" and hub.display[4] == 5


def test_moved_xbox_pad_takes_the_freed_index_and_number():
    backend, vg, xi = make_indexed(real={0, 1, 2})
    hub = ControllerHub(backend, pc_count=lambda: 3)
    hub.assign_client("a")
    hub.assign_client("a", 5)
    assert hub.pad_type(5) == "xbox" and hub.pads[5].xinput_index == 3 and hub.display == {5: 4}


def test_display_unique_and_stable_without_xinput():
    hub = ControllerHub(DemoBackend(), pc_count=lambda: 0)
    hub.assign_client("a", 1)
    hub.assign_client("b", 3)
    hub.assign_client("c", 2)
    shown = [hub.display[n] for n in (1, 2, 3)]
    assert shown == [1, 3, 2] and len(set(shown)) == 3
    hub.remove_client("b")  # slot 3 empties -> its number is released
    assert 3 not in hub.display and hub.displays()["3"] is None


def make_host_detector_win(backend):
    orig = backends.sys.platform
    backends.sys.platform = "win32"
    try:
        return make_host_detector(backend)
    finally:
        backends.sys.platform = orig


@pytest.fixture
def env():
    clients = []

    def make(**kw):
        kw.setdefault("host_poll", None)
        app, sio = create_app(kw.pop("backend", None) or DemoBackend(), **kw)

        def connect(**query):
            qs = "&".join(f"{k}={v}" for k, v in query.items())
            c = sio.test_client(app, query_string=qs or None)
            clients.append(c)
            return c

        return app, sio, connect

    yield make
    for c in clients:
        if c.is_connected():
            c.disconnect()


def test_pc_pad_unplugging_mid_game_does_not_renumber_phones(env):
    names = ["Xbox controller"] * 3
    app, _, connect = env(host_detector=lambda: list(names))
    lobby = connect(type="lobby")
    phones = [connect() for _ in range(3)]
    assert [received(p)["controller_assigned"][0]["display"] for p in phones] == [4, 5, 6]
    received(lobby)
    names.pop()  # a wireless pad on the PC switches itself off
    app.extensions["owc_poll_host"]()
    info = received(lobby)["host_info"][-1]
    assert info["pc_controllers"] == 2
    assert info["display"] == {"1": 4, "2": 5, "3": 6, **{str(n): None for n in range(4, 9)}}
    phones[1].disconnect()
    connect()  # a new phone takes slot 2 again; 4 and 6 are live, so it gets 5 (2 + 1 + 1 -> 4 taken)
    info = received(lobby)["host_info"][-1]
    assert info["display"]["2"] == 5
    vals = [v for v in info["display"].values() if v is not None]
    assert len(vals) == len(set(vals))


def test_pc_controllers_clamped_server_side(env):
    app, _, connect = env(pc_controllers=40)
    assert app.test_client().get("/status").get_json()["pc_controllers"] == 8
    app2, _, connect2 = env(host_detector=lambda: ["pad"] * 12)
    assert received(connect2())["host_info"][-1]["pc_controllers"] == 8


# ---------------------------------------------------------------- 3. forced xbox counting
def test_forced_xbox_counts_only_pads_with_an_xinput_index():
    backend, vg, state = make_vigem(real=1, pad_type="xbox")
    hub = ControllerHub(backend)
    for i in range(4):
        hub.assign_client(f"p{i}")
    assert types_by_slot(hub) == {n: "xbox" for n in (1, 2, 3, 4)}
    assert backend.own_xinput_pads() == 3
    assert len(make_host_detector_win(backend)()) == 1


def test_forced_xbox_counts_with_indexes():
    backend, vg, xi = make_indexed(real={0}, pad_type="xbox")
    hub = ControllerHub(backend)
    for i in range(4):
        hub.assign_client(f"p{i}")
    assert len(make_host_detector_win(backend)()) == 1
    assert hub.pads[4].xinput_index is None


# ---------------------------------------------------------------- 4. detector vs plug/unplug
def test_windows_detector_waits_for_a_pad_being_plugged():
    backend, vg, state = make_vigem(real=3)
    detect = make_host_detector_win(backend)
    got = []
    with backend.lock:  # an open() is between "plugged" and "XInput lists it"
        t = threading.Thread(target=lambda: got.append(len(detect())))
        t.start()
        time.sleep(0.05)
        assert not got
        vg.VX360Gamepad()  # half-plugged pad: XInput sees 4, x360 count not yet updated
    t.join(1)
    assert t.is_alive() is False and got


def test_windows_detector_consistent_during_lagging_join():
    """XInput lists a new X360 pad a moment later: a poll during the join never undercounts."""
    vg = FakeVG()
    seen: dict = {}

    def lagging_probe():
        for t in vg.live_x360:
            seen[id(t)] = seen.get(id(t), 0) + 1
        return min(4, 3 + sum(1 for t in vg.live_x360 if seen[id(t)] >= 3))

    backend = VigemBackend("auto", vg=vg, xinput_probe=lagging_probe, sleep=lambda s: time.sleep(0.01))
    detect = make_host_detector_win(backend)
    counts = []
    stop = threading.Event()

    def poll():
        while not stop.is_set():
            counts.append(len(detect()))

    t = threading.Thread(target=poll)
    t.start()
    try:
        ControllerHub(backend).assign_client("a")
    finally:
        stop.set()
        t.join()
    assert counts and set(counts) == {3}


# ---------------------------------------------------------------- 5. host_info ordering
def test_host_info_broadcasts_never_end_stale(env):
    names = ["Xbox Wireless Controller"]
    app, sio, connect = env(host_detector=lambda: list(names))
    lobby = connect(type="lobby")
    lobby.get_received()
    real_emit = sio.emit
    gate, entered = threading.Event(), threading.Event()

    def slow_emit(event, *a, **kw):
        if event == "host_info" and threading.current_thread().name == "T1":
            entered.set()
            gate.wait(2)
        return real_emit(event, *a, **kw)

    sio.emit = slow_emit
    poll = app.extensions["owc_poll_host"]
    names.append("8BitDo Pro 2")
    t1 = threading.Thread(target=poll, name="T1")
    t1.start()
    entered.wait(2)
    names.pop()
    t2 = threading.Thread(target=poll, name="T2")
    t2.start()
    time.sleep(0.05)
    gate.set()
    t1.join(2)
    t2.join(2)
    seen = [r["args"][0]["pc_controllers"] for r in lobby.get_received() if r["name"] == "host_info"]
    truth = app.test_client().get("/status").get_json()["pc_controllers"]
    assert seen and seen[-1] == truth == 1


# ---------------------------------------------------------------- 6. env validation
@pytest.mark.parametrize("var, value", [
    ("OWC_PAD_TYPE", "DualShock4"), ("OWC_MAX_PLAYERS", "12"), ("OWC_MAX_PLAYERS", "many"),
    ("OWC_PC_CONTROLLERS", "40"), ("OWC_PC_CONTROLLERS", "-1"), ("OWC_PC_CONTROLLERS", "two"),
])
def test_invalid_env_defaults_are_clear_errors(monkeypatch, capsys, var, value):
    monkeypatch.setenv(var, value)
    with pytest.raises(SystemExit):
        build_parser().parse_args([])
    assert var in capsys.readouterr().err


def test_valid_env_defaults_and_cli_wins(monkeypatch):
    monkeypatch.setenv("OWC_PAD_TYPE", " Ds4 ")
    monkeypatch.setenv("OWC_PC_CONTROLLERS", "")
    a = build_parser().parse_args([])
    assert (a.pad_type, a.pc_controllers, a.max_players) == ("ds4", None, 8)
    monkeypatch.setenv("OWC_PAD_TYPE", "nope")
    assert build_parser().parse_args(["--pad-type", "xbox"]).pad_type == "xbox"
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--pc-controllers", "9"])


# ---------------------------------------------------------------- 7. Steam virtual twins on Linux
def test_linux_detector_skips_steam_virtual_gamepads(monkeypatch):
    BTN_SOUTH = 0x130
    devices = {
        "/dev/input/event1": ("Xbox Wireless Controller", 0x045E, 0x0B13),
        "/dev/input/event2": ("Microsoft X-Box 360 pad 0", 0x28DE, 0x11FF),  # Steam twin of a phone pad
        "/dev/input/event3": ("Microsoft X-Box 360 pad 1", 0x28DE, 0x11FF),  # Steam twin of the real pad
        "/dev/input/event4": ("Open Web Controller Pad 1", 0x045E, 0x028E),
    }

    class Dev:
        def __init__(self, path):
            self.name, vendor, product = devices[path]
            self.info = types.SimpleNamespace(vendor=vendor, product=product, bustype=3, version=1)

        def capabilities(self):
            return {1: [BTN_SOUTH]}

        def close(self):
            pass

    fake = types.ModuleType("evdev")
    fake.list_devices = lambda: list(devices)
    fake.InputDevice = Dev
    fake.ecodes = types.SimpleNamespace(EV_KEY=1, BTN_GAMEPAD=BTN_SOUTH, BTN_SOUTH=BTN_SOUTH)
    monkeypatch.setitem(sys.modules, "evdev", fake)
    monkeypatch.setattr(backends.sys, "platform", "linux")
    assert make_host_detector(DemoBackend())() == ["Xbox Wireless Controller"]
