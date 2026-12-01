"""v2.1.0: eight phone slots, Windows pad-type selection (Xbox 360 -> DualShock 4), host-attached
("PC") controller detection and the `host_info` event. No Windows here: vgamepad and XInput are faked."""

import sys
import types

import pytest

from owc import backends
from owc.backends import BackendError, DemoBackend, PadState, VigemBackend, make_host_detector
from owc.cli import build_parser
from owc.server import ControllerHub, create_app, parse_slot


# ---------------------------------------------------------------- fakes
class _Names:
    """Enum stand-in: every attribute is its own name."""

    def __getattr__(self, name):
        return name


class FakeVG:
    """Just enough of the vgamepad module. Tracks live X360 targets so a fake XInput can count them."""

    def __init__(self):
        self.XUSB_BUTTON = self.DS4_BUTTONS = self.DS4_SPECIAL_BUTTONS = self.DS4_DPAD_DIRECTIONS = _Names()
        self.live_x360: list = []
        self.created: list = []
        vg = self

        class _Base:
            def __init__(self):
                self.reset()
                self.callback = None
                vg.created.append(self)

            def reset(self):
                self.buttons, self.special, self.dpad = set(), set(), "DS4_BUTTON_DPAD_NONE"
                self.sticks, self.triggers = {}, {}

            def press_button(self, button):
                self.buttons.add(button)

            def press_special_button(self, special_button):
                self.special.add(special_button)

            def directional_pad(self, direction):
                self.dpad = direction

            def left_joystick_float(self, x_value_float, y_value_float):
                self.sticks["l"] = (x_value_float, y_value_float)

            def right_joystick_float(self, x_value_float, y_value_float):
                self.sticks["r"] = (x_value_float, y_value_float)

            def left_joystick(self, x_value, y_value):
                self.sticks["l"] = (x_value, y_value)

            def right_joystick(self, x_value, y_value):
                self.sticks["r"] = (x_value, y_value)

            def left_trigger_float(self, value_float):
                self.triggers["l"] = value_float

            def right_trigger_float(self, value_float):
                self.triggers["r"] = value_float

            def left_trigger(self, value):
                self.triggers["l"] = value

            def right_trigger(self, value):
                self.triggers["r"] = value

            def update(self):
                pass

            def register_notification(self, callback_function):
                self.callback = callback_function

            def unregister_notification(self):
                self.callback = None

        class VX360Gamepad(_Base):
            def __init__(self):
                super().__init__()
                vg.live_x360.append(self)

            def update(self):
                pass

        class VDS4Gamepad(_Base):
            pass

        self.VX360Gamepad = VX360Gamepad
        self.VDS4Gamepad = VDS4Gamepad


def make_vigem(real: int = 0, pad_type: str = "auto", xinput: bool = True):
    vg = FakeVG()
    state = {"real": real}

    def probe():  # XInput counts real pads AND our live virtual X360 pads, at most 4 user indexes
        return min(4, state["real"] + len(vg.live_x360))

    backend = VigemBackend(pad_type, vg=vg, xinput_probe=probe if xinput else None, sleep=lambda s: None)
    return backend, vg, state


@pytest.fixture(autouse=True)
def _x360_unplug(monkeypatch):
    """Closing a fake X360 pad unplugs it from the fake XInput (vgamepad does that in __del__)."""
    orig = backends.VigemPad._close

    def patched(self):
        target = getattr(self, "pad", None)
        vg = getattr(self, "vg", None)
        cb = self.on_closed

        def unplug(*args):  # vgamepad unplugs as the target is dropped, before on_closed runs
            if vg is not None and target in getattr(vg, "live_x360", []):
                vg.live_x360.remove(target)
            if cb is not None:
                cb(*args)

        self.on_closed = unplug
        try:
            orig(self)
        finally:
            self.on_closed = cb

    monkeypatch.setattr(backends.VigemPad, "_close", patched)


def types_of(hub):
    return [hub.pad_type(n) for n in hub.slots if hub.pad_type(n)]


# ---------------------------------------------------------------- pad-type selection
def test_three_real_controllers_then_three_phones_get_xbox_ds4_ds4():
    backend, _, _ = make_vigem(real=3)
    hub = ControllerHub(backend)
    for i in range(3):
        assert hub.assign_client(f"p{i}")[1]
    assert types_of(hub) == ["xbox", "ds4", "ds4"]
    assert backend.own_xinput_pads() == 1


def test_no_real_controllers_four_xbox_then_ds4():
    backend, _, _ = make_vigem(real=0)
    hub = ControllerHub(backend)
    for i in range(6):
        hub.assign_client(f"p{i}")
    assert types_of(hub) == ["xbox"] * 4 + ["ds4"] * 2


def test_freed_xinput_index_is_reused_by_the_next_pad():
    backend, vg, _ = make_vigem(real=0)
    hub = ControllerHub(backend)
    for i in range(5):
        hub.assign_client(f"p{i}")
    hub.remove_client("p1")  # slot 2 (xbox) unplugged -> an XInput index is free again
    assert backend.own_xinput_pads() == 3 and len(vg.live_x360) == 3
    hub.assign_client("p9")
    assert hub.assign["p9"] == 2 and hub.pad_type(2) == "xbox"


def test_without_xinput_dll_counts_only_our_own_pads():
    backend, _, _ = make_vigem(real=3, xinput=False)  # real pads invisible without XInput
    hub = ControllerHub(backend)
    for i in range(5):
        hub.assign_client(f"p{i}")
    assert types_of(hub) == ["xbox"] * 4 + ["ds4"]


@pytest.mark.parametrize("forced", ["xbox", "ds4"])
def test_forced_pad_type(forced):
    backend, _, _ = make_vigem(real=3, pad_type=forced)
    hub = ControllerHub(backend)
    for i in range(6):
        hub.assign_client(f"p{i}")
    assert types_of(hub) == [forced] * 6


def test_unknown_pad_type_rejected():
    with pytest.raises(BackendError):
        VigemBackend("switch", vg=FakeVG())


def test_waits_for_xinput_to_list_a_new_x360_pad():
    """XInput may list a freshly plugged pad a moment later: the next choice must still see it."""
    vg = FakeVG()
    seen: dict = {}  # pad -> probes since it was plugged; XInput lists it from the 3rd probe on

    def lagging_probe():
        for t in vg.live_x360:
            seen[id(t)] = seen.get(id(t), 0) + 1
        visible = sum(1 for t in vg.live_x360 if seen[id(t)] >= 3)
        return min(4, 3 + visible)

    backend = VigemBackend("auto", vg=vg, xinput_probe=lagging_probe, sleep=lambda s: None)
    hub = ControllerHub(backend)
    hub.assign_client("a")
    hub.assign_client("b")
    assert types_of(hub) == ["xbox", "ds4"]


# ---------------------------------------------------------------- DS4 mapping
def _ds4(on_rumble=None):
    vg = FakeVG()
    pad = backends.VigemDS4Pad(vg, 5, on_rumble)
    return pad, pad.pad


def test_ds4_buttons_specials_and_triggers():
    pad, t = _ds4()
    pad.apply(PadState(frozenset({"a", "b", "x", "y", "lb", "rb", "ls", "rs", "back", "start", "guide"}),
                       lt=0.5, rt=0.0))
    assert t.buttons == {"DS4_BUTTON_CROSS", "DS4_BUTTON_CIRCLE", "DS4_BUTTON_SQUARE", "DS4_BUTTON_TRIANGLE",
                         "DS4_BUTTON_SHOULDER_LEFT", "DS4_BUTTON_SHOULDER_RIGHT", "DS4_BUTTON_THUMB_LEFT",
                         "DS4_BUTTON_THUMB_RIGHT", "DS4_BUTTON_SHARE", "DS4_BUTTON_OPTIONS",
                         "DS4_BUTTON_TRIGGER_LEFT"}
    assert t.special == {"DS4_SPECIAL_BUTTON_PS"}
    assert t.triggers == {"l": 0.5, "r": 0.0}


@pytest.mark.parametrize("held, direction", [
    ((), "NONE"), (("up",), "NORTH"), (("down",), "SOUTH"), (("left",), "WEST"), (("right",), "EAST"),
    (("up", "left"), "NORTHWEST"), (("up", "right"), "NORTHEAST"),
    (("down", "left"), "SOUTHWEST"), (("down", "right"), "SOUTHEAST"),
    (("up", "down"), "NONE"), (("up", "down", "left"), "WEST"),
])
def test_ds4_dpad_including_diagonals(held, direction):
    pad, t = _ds4()
    pad.apply(PadState(frozenset(held)))
    assert t.dpad == f"DS4_BUTTON_DPAD_{direction}"
    assert not t.buttons  # the d-pad is a hat on DS4, never buttons


def test_ds4_sticks_keep_screen_orientation():
    """DS4 report Y grows downwards (0 = up), like our screen coords: no inversion (X360 inverts)."""
    pad, t = _ds4()
    pad.apply(PadState(lx=0.25, ly=-1.0, rx=-0.5, ry=0.75))
    assert t.sticks == {"l": (0.25, -1.0), "r": (-0.5, 0.75)}


def test_ds4_rumble_notification():
    got = []
    pad, t = _ds4(on_rumble=lambda slot, large, small: got.append((slot, large, small)))
    t.callback(None, None, 255, 51, object(), None)  # vgamepad's 6-arg DS4 notification
    assert got == [(5, 1.0, 0.2)]
    pad.close()
    assert pad.pad is None
    pad.close()  # idempotent


def test_x360_close_releases_xinput_count():
    backend, vg, _ = make_vigem()
    pad = backend.open(1)
    assert backend.own_xinput_pads() == 1
    pad.close()
    assert backend.own_xinput_pads() == 0


# ---------------------------------------------------------------- host-attached controllers
def test_windows_detector_subtracts_our_own_pads(monkeypatch):
    backend, _, state = make_vigem(real=2)
    monkeypatch.setattr(backends.sys, "platform", "win32")
    detect = make_host_detector(backend)
    assert len(detect()) == 2
    backend.open(1)
    backend.open(2)
    assert len(detect()) == 2  # XInput now sees 4, two of them ours
    state["real"] = 1
    assert len(detect()) == 1


def test_linux_detector_by_capability_excluding_our_pads(monkeypatch):
    BTN_SOUTH, KEY_A = 0x130, 30
    devices = {
        "/dev/input/event1": ("Xbox Wireless Controller", [BTN_SOUTH, 0x131]),
        "/dev/input/event2": ("Open Web Controller Pad 1", [BTN_SOUTH]),
        "/dev/input/event3": ("AT Translated Set 2 keyboard", [KEY_A]),
        "/dev/input/event4": ("8BitDo Pro 2", [BTN_SOUTH]),
    }

    class Dev:
        def __init__(self, path):
            if path == "/dev/input/event9":
                raise PermissionError(path)
            self.name, self._keys = devices[path]

        def capabilities(self):
            return {1: self._keys}

        def close(self):
            pass

    ecodes = types.SimpleNamespace(EV_KEY=1, BTN_GAMEPAD=BTN_SOUTH, BTN_SOUTH=BTN_SOUTH)
    fake = types.ModuleType("evdev")
    fake.list_devices = lambda: [*devices, "/dev/input/event9"]
    fake.InputDevice = Dev
    fake.ecodes = ecodes
    monkeypatch.setitem(sys.modules, "evdev", fake)
    monkeypatch.setattr(backends.sys, "platform", "linux")
    assert make_host_detector(DemoBackend())() == ["Xbox Wireless Controller", "8BitDo Pro 2"]


# ---------------------------------------------------------------- server: slots, host_info, /status
def received(client):
    out = {}
    for r in client.get_received():
        out.setdefault(r["name"], []).append(r["args"][0] if r["args"] else None)
    return out


@pytest.fixture
def make_env():
    clients = []

    def make(**kw):
        kw.setdefault("host_poll", None)
        app, sio = create_app(DemoBackend(), **kw)

        def connect(**query):
            qs = "&".join(f"{k}={v}" for k, v in query.items())
            c = sio.test_client(app, query_string=qs or None)
            clients.append(c)
            return c

        return app, connect

    yield make
    for c in clients:
        if c.is_connected():
            c.disconnect()


def test_eight_slots_then_ninth_phone_shares_least_used(make_env):
    app, connect = make_env()
    phones = [connect() for _ in range(9)]
    slots = [received(p)["controller_assigned"][0]["controller"] for p in phones]
    assert slots == [1, 2, 3, 4, 5, 6, 7, 8, 1]
    assert app.extensions["owc_hub"].status() == {"1": 2, **{str(n): 1 for n in range(2, 9)}}


def test_select_controller_range(make_env):
    app, connect = make_env()
    c = connect()
    c.get_received()
    for n in (5, 8):
        c.emit("select_controller", {"controller": n})
        r = received(c)["controller_assigned"][-1]
        assert r["success"] is True and r["controller"] == n and r["pad_type"] == "demo"
    c.emit("select_controller", {"controller": 9})
    r = received(c)["controller_assigned"][-1]
    assert r["success"] is False and r["controller"] == 8 and r["error"].endswith("(expected 1-8)")


def test_max_players_option(make_env):
    app, connect = make_env(max_players=3)
    phones = [connect() for _ in range(4)]
    assert [received(p)["controller_assigned"][0]["controller"] for p in phones] == [1, 2, 3, 1]
    phones[0].get_received()
    phones[0].emit("select_controller", {"controller": 4})
    assert received(phones[0])["controller_assigned"][-1]["success"] is False
    assert app.test_client().get("/status").get_json()["players_max"] == 3
    assert parse_slot(4, 3) is None and parse_slot(3, 3) == 3
    with pytest.raises(ValueError):
        ControllerHub(DemoBackend(), max_players=9)


def test_host_info_on_connect_and_on_change(make_env):
    names = ["Xbox Wireless Controller"]
    app, connect = make_env(host_detector=lambda: list(names))
    lobby = connect(type="lobby")
    lobby.emit("join_lobby")
    info = received(lobby)["host_info"][0]
    assert info == {"players_max": 8, "pc_controllers": 1, "pc_controller_names": ["Xbox Wireless Controller"],
                    "pad_types": {str(n): None for n in range(1, 9)}, "display": {str(n): None for n in range(1, 9)}}

    phone = connect()
    got = received(phone)
    assert got["controller_assigned"][0]["pad_type"] == "demo"
    assert got["host_info"][-1]["pad_types"]["1"] == "demo"
    assert received(lobby)["host_info"][-1]["pad_types"]["1"] == "demo"  # pad created -> broadcast

    names.append("8BitDo Pro 2")  # a controller is plugged into the PC
    app.extensions["owc_poll_host"]()
    for c in (lobby, phone):
        last = received(c)["host_info"][-1]
        assert last["pc_controllers"] == 2 and last["pc_controller_names"][1] == "8BitDo Pro 2"

    app.extensions["owc_poll_host"]()  # nothing changed -> no event
    assert "host_info" not in received(lobby)

    phone.disconnect()  # pad closed -> broadcast
    assert received(lobby)["host_info"][-1]["pad_types"]["1"] is None


def test_pc_controllers_override_and_status_fields(make_env):
    app, connect = make_env(pc_controllers=3, host_detector=lambda: pytest.fail("override skips detection"))
    connect()
    data = app.test_client().get("/status").get_json()
    assert data["players_max"] == 8
    assert data["pc_controllers"] == 3
    assert data["pc_controller_names"] == ["PC controller"] * 3
    assert data["pad_types"] == {"1": "demo", **{str(n): None for n in range(2, 9)}}
    assert data["controllers"] == {"1": 1, **{str(n): 0 for n in range(2, 9)}}


def test_detector_failure_is_harmless(make_env):
    def boom():
        raise OSError("no /dev/input")

    app, connect = make_env(host_detector=boom)
    assert received(connect())["host_info"][-1]["pc_controllers"] == 0


# ---------------------------------------------------------------- CLI
def test_cli_options(monkeypatch):
    a = build_parser().parse_args([])
    assert (a.max_players, a.pad_type, a.pc_controllers) == (8, "auto", None)
    a = build_parser().parse_args(["--max-players", "5", "--pad-type", "ds4", "--pc-controllers", "2"])
    assert (a.max_players, a.pad_type, a.pc_controllers) == (5, "ds4", 2)
    for bad in (["--max-players", "9"], ["--max-players", "0"], ["--pad-type", "switch"]):
        with pytest.raises(SystemExit):
            build_parser().parse_args(bad)
    monkeypatch.setenv("OWC_MAX_PLAYERS", "6")
    monkeypatch.setenv("OWC_PAD_TYPE", "XBOX")
    monkeypatch.setenv("OWC_PC_CONTROLLERS", "1")
    a = build_parser().parse_args([])
    assert (a.max_players, a.pad_type, a.pc_controllers) == (6, "xbox", 1)
