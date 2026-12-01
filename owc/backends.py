"""Virtual gamepad backends.

Every backend exposes the same tiny interface so the server never has to care
which driver is in use:

    backend = create_backend("auto")
    pad = backend.open(slot, on_rumble)   # may raise BackendError
    pad.apply(state)                      # PadState -> virtual device
    pad.close()

Driver modules (vgamepad, evdev) are imported lazily so the app always starts,
even on machines without ViGEmBus or /dev/uinput.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

EVDEV_INSTALL_HINT = (
    "Install it with ONE of: `sudo apt install python3-evdev` (system Python), "
    "`pipx inject open-web-controller evdev` (pipx), or "
    f"`{sys.executable} -m pip install evdev` (needs gcc + python3-dev to build)"
)
log = logging.getLogger("owc.backend")

BUTTONS = (
    "a", "b", "x", "y",
    "up", "down", "left", "right",
    "start", "back", "guide",
    "lb", "rb", "ls", "rs",
)

# (slot, large 0..1, small 0..1)
RumbleCallback = Callable[[int, float, float], None]


class BackendError(RuntimeError):
    """Raised when a backend or a virtual pad cannot be created."""


@dataclass
class PadState:
    """Normalized gamepad state. Sticks are -1..1 in *screen* coords (y<0 is up)."""

    buttons: frozenset = field(default_factory=frozenset)
    lx: float = 0.0
    ly: float = 0.0
    rx: float = 0.0
    ry: float = 0.0
    lt: float = 0.0
    rt: float = 0.0


def to_int16(v: float) -> int:
    """Map -1..1 to -32767..32767 (symmetric, never overflows int16)."""
    v = max(-1.0, min(1.0, float(v)))
    return int(round(v * 32767))


def to_u8(v: float) -> int:
    v = max(0.0, min(1.0, float(v)))
    return int(round(v * 255))


class Pad:
    pad_type = "unknown"  # reported to clients: "xbox" | "ds4" | "uinput" | "demo"

    def apply(self, state: PadState) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        pass


class Backend:
    name = "base"
    description = ""

    def own_xinput_pads(self) -> int:
        """Live virtual pads of ours that XInput can see (Windows X360 only)."""
        return 0

    def open(self, slot: int, on_rumble: RumbleCallback | None = None) -> Pad:
        raise NotImplementedError  # pragma: no cover


# ---------------------------------------------------------------- demo
class DemoPad(Pad):
    pad_type = "demo"

    def __init__(self, slot: int):
        self.slot = slot
        self.state = PadState()
        self.history: list[PadState] = []

    def apply(self, state: PadState) -> None:
        if state.buttons != self.state.buttons:
            log.info("[demo] pad %d buttons: %s", self.slot, ",".join(sorted(state.buttons)) or "-")
        self.state = state
        self.history.append(state)
        del self.history[:-50]

    def close(self) -> None:
        log.info("[demo] pad %d closed", self.slot)


class DemoBackend(Backend):
    name = "demo"
    description = "no driver, inputs are only logged"

    def __init__(self):
        self.pads: dict[int, DemoPad] = {}

    def open(self, slot, on_rumble=None):
        pad = DemoPad(slot)
        self.pads[slot] = pad
        log.info("[demo] pad %d opened", slot)
        return pad


# ---------------------------------------------------------------- ViGEm (Windows)
def _register_rumble(pad, slot: int, on_rumble: RumbleCallback | None):
    """Forward the driver's motor notifications to on_rumble. Returns the callback (keep a ref) or None.
    vgamepad calls it with 6 positional args (X360: led_number, DS4: lightbar_color as 5th)."""
    if on_rumble is None:
        return None

    def _cb(client, target, large_motor, small_motor, _led_or_lightbar, user_data):
        try:
            on_rumble(slot, large_motor / 255.0, small_motor / 255.0)
        except Exception:  # never let an exception escape into ViGEm's thread
            log.exception("rumble callback failed")

    try:
        pad.register_notification(callback_function=_cb)
        return _cb
    except Exception as e:
        log.warning("rumble unavailable on pad %d: %s", slot, e)
        return None


class VigemPad(Pad):
    """Virtual Xbox 360 pad (XInput user index 0..3 -- at most 4 in total incl. real ones)."""

    pad_type = "xbox"

    def __init__(self, vg, slot: int, on_rumble: RumbleCallback | None):
        self.vg = vg
        self.slot = slot
        self.pad = vg.VX360Gamepad()
        B = vg.XUSB_BUTTON
        self.map = {
            "a": B.XUSB_GAMEPAD_A, "b": B.XUSB_GAMEPAD_B,
            "x": B.XUSB_GAMEPAD_X, "y": B.XUSB_GAMEPAD_Y,
            "up": B.XUSB_GAMEPAD_DPAD_UP, "down": B.XUSB_GAMEPAD_DPAD_DOWN,
            "left": B.XUSB_GAMEPAD_DPAD_LEFT, "right": B.XUSB_GAMEPAD_DPAD_RIGHT,
            "start": B.XUSB_GAMEPAD_START, "back": B.XUSB_GAMEPAD_BACK,
            "guide": B.XUSB_GAMEPAD_GUIDE,
            "lb": B.XUSB_GAMEPAD_LEFT_SHOULDER, "rb": B.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "ls": B.XUSB_GAMEPAD_LEFT_THUMB, "rs": B.XUSB_GAMEPAD_RIGHT_THUMB,
        }
        self._notify = _register_rumble(self.pad, slot, on_rumble)

    def apply(self, s: PadState) -> None:
        p = self.pad
        p.reset()
        for name in s.buttons:
            btn = self.map.get(name)
            if btn is not None:
                p.press_button(button=btn)
        # XInput: +Y is up, screen coords: -y is up -> invert.
        p.left_joystick(x_value=to_int16(s.lx), y_value=to_int16(-s.ly))
        p.right_joystick(x_value=to_int16(s.rx), y_value=to_int16(-s.ry))
        p.left_trigger(value=to_u8(s.lt))
        p.right_trigger(value=to_u8(s.rt))
        p.update()

    on_closed = None  # set by VigemBackend to keep its live X360 count
    close_lock = None  # VigemBackend's lock: unplug + count change happen as one step
    on_closing = None  # called (under close_lock) just before the unplug
    xinput_index = None  # XInput user index (0..3) this X360 pad appeared at, if known

    def close(self) -> None:
        lock = self.close_lock
        if lock is None:
            self._close()
            return
        with lock:
            self._close()

    def _close(self) -> None:
        if getattr(self, "pad", None) is None:
            return
        if self.on_closing is not None:
            self.on_closing(self)
        try:
            if self._notify is not None:
                self.pad.unregister_notification()
        except Exception:
            pass
        try:
            self.pad.reset()
            self.pad.update()
        finally:
            self.pad = None  # vgamepad unplugs the target on __del__
            if self.on_closed is not None:
                self.on_closed(self)


class VigemDS4Pad(Pad):
    """Virtual DualShock 4 pad: used once XInput's 4 user indexes are taken. Steam (PlayStation
    configuration support), SDL games and most emulators see it; XInput-only games do not."""

    pad_type = "ds4"

    def __init__(self, vg, slot: int, on_rumble: RumbleCallback | None):
        self.vg = vg
        self.slot = slot
        self.pad = vg.VDS4Gamepad()
        B, S, D = vg.DS4_BUTTONS, vg.DS4_SPECIAL_BUTTONS, vg.DS4_DPAD_DIRECTIONS
        self.map = {
            "a": B.DS4_BUTTON_CROSS, "b": B.DS4_BUTTON_CIRCLE,
            "x": B.DS4_BUTTON_SQUARE, "y": B.DS4_BUTTON_TRIANGLE,
            "lb": B.DS4_BUTTON_SHOULDER_LEFT, "rb": B.DS4_BUTTON_SHOULDER_RIGHT,
            "ls": B.DS4_BUTTON_THUMB_LEFT, "rs": B.DS4_BUTTON_THUMB_RIGHT,
            "back": B.DS4_BUTTON_SHARE, "start": B.DS4_BUTTON_OPTIONS,
        }
        self.special = {"guide": S.DS4_SPECIAL_BUTTON_PS}
        self.l2, self.r2 = B.DS4_BUTTON_TRIGGER_LEFT, B.DS4_BUTTON_TRIGGER_RIGHT
        # (dx, dy) with screen coords (dy<0 = up) -> hat direction; opposite directions cancel.
        self.dpad = {
            (0, 0): D.DS4_BUTTON_DPAD_NONE,
            (0, -1): D.DS4_BUTTON_DPAD_NORTH, (1, -1): D.DS4_BUTTON_DPAD_NORTHEAST,
            (1, 0): D.DS4_BUTTON_DPAD_EAST, (1, 1): D.DS4_BUTTON_DPAD_SOUTHEAST,
            (0, 1): D.DS4_BUTTON_DPAD_SOUTH, (-1, 1): D.DS4_BUTTON_DPAD_SOUTHWEST,
            (-1, 0): D.DS4_BUTTON_DPAD_WEST, (-1, -1): D.DS4_BUTTON_DPAD_NORTHWEST,
        }
        self._notify = _register_rumble(self.pad, slot, on_rumble)

    def apply(self, s: PadState) -> None:
        p, b = self.pad, s.buttons
        p.reset()
        for name in b:
            btn = self.map.get(name)
            if btn is not None:
                p.press_button(button=btn)
            elif name in self.special:
                p.press_special_button(special_button=self.special[name])
        dx = (1 if "right" in b else 0) - (1 if "left" in b else 0)
        dy = (1 if "down" in b else 0) - (1 if "up" in b else 0)
        p.directional_pad(direction=self.dpad[(dx, dy)])
        # DS4 report: Y grows downwards (0 = up, 255 = down) like screen coords -> NO inversion
        # (unlike XInput). vgamepad's *_float helpers map -1..1 linearly to 1..255.
        p.left_joystick_float(x_value_float=_clamp(s.lx), y_value_float=_clamp(s.ly))
        p.right_joystick_float(x_value_float=_clamp(s.rx), y_value_float=_clamp(s.ry))
        lt, rt = _clamp(s.lt, 0.0), _clamp(s.rt, 0.0)
        p.left_trigger_float(value_float=lt)
        p.right_trigger_float(value_float=rt)
        if lt > 0:  # a real DS4 also sets the digital L2/R2 bits while the trigger is pulled
            p.press_button(button=self.l2)
        if rt > 0:
            p.press_button(button=self.r2)
        p.update()

    on_closed = None
    close_lock = None
    on_closing = None
    xinput_index = None
    close = VigemPad.close
    _close = VigemPad._close


def _clamp(v: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(v)))


XINPUT_DLLS = ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll")
XINPUT_USERS = 4
PAD_TYPES = ("auto", "xbox", "ds4")


def make_xinput_probe():
    """Return a callable -> frozenset of connected XInput user indexes (0..3), or None if no XInput
    DLL could be loaded (non-Windows, stripped Windows). Counts real AND virtual X360 pads."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes  # noqa: PLC0415
    except Exception:  # pragma: no cover
        return None
    dll = None
    for name in XINPUT_DLLS:
        try:
            dll = ctypes.WinDLL(name)  # type: ignore[attr-defined]
            break
        except OSError:
            continue
    if dll is None:
        return None

    class XINPUT_STATE(ctypes.Structure):  # dwPacketNumber + XINPUT_GAMEPAD (12 bytes)
        _fields_ = [("dwPacketNumber", ctypes.c_uint32), ("_gamepad", ctypes.c_ubyte * 12)]

    get_state = dll.XInputGetState
    get_state.argtypes = [ctypes.c_uint32, ctypes.POINTER(XINPUT_STATE)]
    get_state.restype = ctypes.c_uint32

    def probe() -> frozenset:
        st = XINPUT_STATE()
        return frozenset(i for i in range(XINPUT_USERS) if get_state(i, ctypes.byref(st)) == 0)

    return probe


def _xinput_snapshot(probe) -> tuple[int, frozenset | None] | None:
    """(connected count, connected indexes or None) from a probe returning indexes or a count."""
    if probe is None:
        return None
    try:
        v = probe()
    except Exception as e:
        log.debug("XInput probe failed: %s", e)
        return None
    if isinstance(v, (set, frozenset, list, tuple)):
        idx = frozenset(int(i) for i in v)
        return len(idx), idx
    return int(v), None


class VigemBackend(Backend):
    name = "vigem"
    description = "ViGEmBus virtual Xbox 360 / DualShock 4 controllers (Windows)"

    # After plugging an X360 pad, wait (bounded) until XInput lists it, so the next phone's choice
    # sees it. Pad creation is already slow and never on the input hot path.
    XINPUT_SETTLE = 1.0

    def __init__(self, pad_type: str = "auto", *, vg=None, xinput_probe=None, sleep=time.sleep):
        """`vg` (the vgamepad module) and `xinput_probe` (() -> connected XInput indexes or count)
        are injectable for tests; by default the real ones are loaded."""
        pad_type = (pad_type or "auto").strip().lower()
        if pad_type not in PAD_TYPES:
            raise BackendError(f"unknown pad type {pad_type!r}; choose from {', '.join(PAD_TYPES)}")
        self.pad_type = pad_type
        if vg is None:
            if sys.platform != "win32":
                raise BackendError("vigem backend only works on Windows")
            try:
                import vgamepad as vg  # noqa: PLC0415 - lazy on purpose
            except Exception as e:  # ImportError, or vgamepad failing to reach ViGEmBus
                raise BackendError(
                    f"vgamepad/ViGEmBus not available ({e}). Install ViGEmBus and run: pip install vgamepad"
                ) from e
            if xinput_probe is None:
                xinput_probe = make_xinput_probe()
        self.vg = vg
        self.xinput_probe = xinput_probe
        self.sleep = sleep
        # Serializes "choose type + plug" and "unplug" so concurrent joins, and the PC-controller poll,
        # see a consistent picture. Re-entrant: a pad's close calls back into _x360_closed.
        self.lock = threading.RLock()
        self.x360_live = 0
        self.x360_pads: set = set()  # live X360 pads that took an XInput user index
        if pad_type == "ds4":
            self.description = "ViGEmBus virtual DualShock 4 controllers (Windows)"
        elif pad_type == "xbox":
            self.description = "ViGEmBus virtual Xbox 360 controllers (Windows)"

    def own_xinput_pads(self) -> int:
        """Our live X360 pads that hold an XInput user index (a 5th X360 pad gets none)."""
        if self.xinput_probe is None:
            return self.x360_live
        return len(self.x360_pads)

    def xinput_snapshot(self) -> tuple[int, frozenset | None] | None:
        return _xinput_snapshot(self.xinput_probe)

    def xinput_connected(self) -> int | None:
        snap = self.xinput_snapshot()
        return None if snap is None else snap[0]

    def pc_controller_count(self) -> int | None:
        """XInput pads that are not ours, read under the lock so a pad being plugged or unplugged is
        never half counted. None without XInput."""
        with self.lock:
            snap = self.xinput_snapshot()
            if snap is None:
                return None
            n, idx = snap
            if idx is not None:
                own = {p.xinput_index for p in self.x360_pads if p.xinput_index is not None}
                unknown = sum(1 for p in self.x360_pads if p.xinput_index is None)
                return max(0, len(idx - own) - unknown)
            return max(0, n - self.own_xinput_pads())

    def choose_pad_type(self) -> str:
        """xbox while XInput has a free user index, else ds4 (or the forced --pad-type)."""
        if self.pad_type != "auto":
            return self.pad_type
        used = self.xinput_connected()
        # No XInput DLL: we can only count our own pads. Our pads may also lag behind in XInput.
        used = self.x360_live if used is None else max(used, self.x360_live)
        return "xbox" if used < XINPUT_USERS else "ds4"

    def _wait_visible(self, pad, before) -> None:
        """Wait (bounded) until XInput lists the new X360 pad, and note the user index it got.
        A pad plugged while all 4 indexes are taken gets none and is not counted as visible."""
        if before is None or before[0] >= XINPUT_USERS:
            return
        self.x360_pads.add(pad)  # an index was free: it takes one (XInput may list it a moment later)
        deadline = time.monotonic() + self.XINPUT_SETTLE
        while True:
            now = self.xinput_snapshot()
            if now is None:
                return
            if before[1] is not None and now[1] is not None:
                new = now[1] - before[1]
                if new:
                    pad.xinput_index = min(new)
                    return
            elif now[0] > before[0]:
                return
            if now[0] >= XINPUT_USERS or time.monotonic() >= deadline:
                return
            self.sleep(0.05)

    def _x360_closing(self, pad) -> None:
        pad.xinput_before_close = self.xinput_snapshot() if pad in self.x360_pads else None

    def _wait_gone(self, pad) -> None:
        """After unplugging: wait (bounded) until XInput drops the pad, so the next choice and the
        PC-controller count do not still see it."""
        before = getattr(pad, "xinput_before_close", None)
        if before is None:
            return
        idx = pad.xinput_index
        deadline = time.monotonic() + self.XINPUT_SETTLE
        while time.monotonic() < deadline:
            now = self.xinput_snapshot()
            if now is None:
                return
            if idx is not None and now[1] is not None:
                if idx not in now[1]:
                    return
            elif now[0] < before[0]:
                return
            self.sleep(0.05)

    def open(self, slot, on_rumble=None):
        with self.lock:
            kind = self.choose_pad_type()
            before = self.xinput_snapshot() if kind == "xbox" else None
            try:
                pad = (VigemPad if kind == "xbox" else VigemDS4Pad)(self.vg, slot, on_rumble)
            except Exception as e:
                raise BackendError(
                    f"could not create ViGEm pad {slot}: {e} (restart the ViGEmBus service or reboot)"
                ) from e
            if kind == "xbox":
                self.x360_live += 1
                pad.on_closed = self._x360_closed
                pad.close_lock = self.lock
                pad.on_closing = self._x360_closing
                self._wait_visible(pad, before)
            log.info("  pad %d is a virtual %s", slot, "Xbox 360" if kind == "xbox" else "DualShock 4")
            return pad

    def _x360_closed(self, pad=None) -> None:
        with self.lock:
            self.x360_live = max(0, self.x360_live - 1)
            if pad is not None and pad in self.x360_pads:
                self.x360_pads.discard(pad)
                self._wait_gone(pad)


# ---------------------------------------------------------------- uinput (Linux)
UINPUT_NAME_PREFIX = "Open Web Controller Pad"


class UinputPad(Pad):
    """Linux virtual pad. Writes only the events whose value changed, then one SYN_REPORT.

    Rumble (best effort): the device advertises EV_FF/FF_RUMBLE; games upload/erase effects
    through the kernel, and a reader thread answers those requests and forwards play/stop as
    motor levels through the slot's rumble callback.
    """

    pad_type = "uinput"

    def __init__(self, evdev, slot: int, on_rumble: RumbleCallback | None = None):
        from evdev import AbsInfo  # noqa: PLC0415
        from evdev import ecodes as e

        self.e = e
        self.slot = slot
        self.on_rumble = on_rumble
        self.map = {
            "a": e.BTN_SOUTH, "b": e.BTN_EAST, "x": e.BTN_NORTH, "y": e.BTN_WEST,
            "start": e.BTN_START, "back": e.BTN_SELECT, "guide": e.BTN_MODE,
            "lb": e.BTN_TL, "rb": e.BTN_TR, "ls": e.BTN_THUMBL, "rs": e.BTN_THUMBR,
        }
        stick = AbsInfo(value=0, min=-32768, max=32767, fuzz=16, flat=128, resolution=0)
        trig = AbsInfo(value=0, min=0, max=255, fuzz=0, flat=0, resolution=0)
        hat = AbsInfo(value=0, min=-1, max=1, fuzz=0, flat=0, resolution=0)
        caps = {
            e.EV_KEY: list(self.map.values()),
            e.EV_ABS: [
                (e.ABS_X, stick), (e.ABS_Y, stick), (e.ABS_RX, stick), (e.ABS_RY, stick),
                (e.ABS_Z, trig), (e.ABS_RZ, trig),
                (e.ABS_HAT0X, hat), (e.ABS_HAT0Y, hat),
            ],
        }
        ff = on_rumble is not None and hasattr(e, "EV_FF") and hasattr(e, "FF_RUMBLE")
        if ff:
            caps[e.EV_FF] = [e.FF_RUMBLE]
        # Microsoft Xbox 360 vendor/product so SDL/Steam apply the standard mapping.
        kw = dict(name=f"{UINPUT_NAME_PREFIX} {slot}", vendor=0x045E, product=0x028E,
                  version=0x110, bustype=e.BUS_USB)
        try:
            self.dev = evdev.UInput(caps, max_effects=16, **kw) if ff else evdev.UInput(caps, **kw)
        except TypeError:  # older python-evdev without max_effects
            caps.pop(getattr(e, "EV_FF", None), None)
            ff = False
            self.dev = evdev.UInput(caps, **kw)
        self.last: dict[tuple[int, int], int] = {}
        self._init_ff()
        if ff:
            self._start_ff()

    def events_for(self, s: PadState) -> list[tuple[int, int, int]]:
        """(type, code, value) for every control whose value differs from what was last written."""
        e, b = self.e, s.buttons
        want = [(e.EV_KEY, code, 1 if name in b else 0) for name, code in self.map.items()]
        want += [
            (e.EV_ABS, e.ABS_HAT0X, (1 if "right" in b else 0) - (1 if "left" in b else 0)),
            (e.EV_ABS, e.ABS_HAT0Y, (1 if "down" in b else 0) - (1 if "up" in b else 0)),
            # evdev convention matches screen coords (negative Y = up), no inversion.
            (e.EV_ABS, e.ABS_X, to_int16(s.lx)), (e.EV_ABS, e.ABS_Y, to_int16(s.ly)),
            (e.EV_ABS, e.ABS_RX, to_int16(s.rx)), (e.EV_ABS, e.ABS_RY, to_int16(s.ry)),
            (e.EV_ABS, e.ABS_Z, to_u8(s.lt)), (e.EV_ABS, e.ABS_RZ, to_u8(s.rt)),
        ]
        last = self.last  # a fresh uinput device starts with every key/axis at 0
        return [ev for ev in want if last.get(ev[:2], 0) != ev[2]]

    def apply(self, s: PadState) -> None:
        changed = self.events_for(s)
        if not changed:
            return
        w = self.dev.write
        for etype, code, value in changed:
            w(etype, code, value)
            self.last[(etype, code)] = value
        self.dev.syn()

    # -- force feedback (best effort; needs a game that uses FF on this pad)
    FF_IDLE_WAIT = 0.5  # s: the reader re-checks `_closed` at least this often even without events

    def _init_ff(self) -> None:
        # effect id -> (large, small, delay_s, length_s); length 0 = until stopped
        self._effects: dict[int, tuple[float, float, float, float]] = {}
        self._playing: dict[int, float] = {}  # effect id -> monotonic start time (after its delay)
        self._sent: tuple[float, float] = (0.0, 0.0)
        self._closed = False
        self._ff_thread = None
        self._wake_r = self._wake_w = None

    def _start_ff(self) -> None:
        import os  # noqa: PLC0415
        import threading  # noqa: PLC0415

        try:
            self._wake_r, self._wake_w = os.pipe()  # self-pipe: close() wakes the reader at once
        except OSError:
            self._wake_r = self._wake_w = None
        self._ff_thread = threading.Thread(target=self._ff_loop, name=f"owc-uinput-ff-{self.slot}", daemon=True)
        self._ff_thread.start()

    def _rumble_now(self, now: float) -> tuple[tuple[float, float], float | None]:
        """Combined motor levels of effects playing at `now` (expiring finished ones) and the
        next time that changes."""
        large = small = 0.0
        nxt = None
        for eid, start in list(self._playing.items()):
            fx = self._effects.get(eid)
            if fx is None:
                self._playing.pop(eid, None)
                continue
            lg, sm, _delay, length = fx
            if now < start:  # still in its replay delay
                nxt = start if nxt is None else min(nxt, start)
                continue
            if length and now >= start + length:  # replay length elapsed
                self._playing.pop(eid, None)
                continue
            large, small = max(large, lg), max(small, sm)
            if length:
                end = start + length
                nxt = end if nxt is None else min(nxt, end)
        return (large, small), nxt

    def _emit_rumble(self, now: float) -> float | None:
        levels, nxt = self._rumble_now(now)
        if levels != self._sent and self.on_rumble is not None:
            self._sent = levels
            try:
                self.on_rumble(self.slot, *levels)
            except Exception:
                log.debug("rumble callback failed", exc_info=True)
        return nxt

    def _handle_ff_event(self, ev, now: float) -> None:
        e = self.e
        if ev.type == e.EV_UINPUT and ev.code == e.UI_FF_UPLOAD:
            up = self.dev.begin_upload(ev.value)
            try:
                rumble = up.effect.u.ff_rumble_effect
                replay = getattr(up.effect, "replay", None)
                delay = max(0, int(getattr(replay, "delay", 0) or 0)) / 1000.0
                length = max(0, int(getattr(replay, "length", 0) or 0)) / 1000.0
                self._effects[up.effect.id] = (rumble.strong_magnitude / 65535.0,
                                               rumble.weak_magnitude / 65535.0, delay, length)
                up.retval = 0
            finally:
                self.dev.end_upload(up)
        elif ev.type == e.EV_UINPUT and ev.code == e.UI_FF_ERASE:
            er = self.dev.begin_erase(ev.value)
            try:
                self._effects.pop(er.effect_id, None)
                self._playing.pop(er.effect_id, None)
                er.retval = 0
            finally:
                self.dev.end_erase(er)
        elif ev.type == e.EV_FF:
            fx = self._effects.get(ev.code)
            if ev.value and fx is not None:  # play (value = repeat count; treated as once)
                self._playing[ev.code] = now + fx[2]
            else:  # stop
                self._playing.pop(ev.code, None)

    def _ff_loop(self) -> None:
        """Answer FF uploads/erases and forward play/stop as motor levels, honouring each effect's
        replay delay/length. Waits with select() on the device and a self-pipe (never an unbounded
        blocking read), so close() can wake and join it."""
        import os  # noqa: PLC0415
        import select  # noqa: PLC0415
        import time  # noqa: PLC0415

        try:
            dev_fd = self.dev.fileno() if hasattr(self.dev, "fileno") else self.dev.fd
        except Exception:
            return
        watch = [dev_fd] + ([self._wake_r] if self._wake_r is not None else [])
        nxt = None
        try:
            while not self._closed:
                now = time.monotonic()
                timeout = self.FF_IDLE_WAIT if nxt is None else max(0.0, min(self.FF_IDLE_WAIT, nxt - now))
                try:
                    ready, _, _ = select.select(watch, [], [], timeout)
                except (OSError, ValueError):  # fd closed under us
                    return
                if self._closed:
                    return
                if self._wake_r in ready:
                    try:
                        os.read(self._wake_r, 64)
                    except OSError:
                        pass
                if dev_fd in ready:
                    try:
                        events = list(self.dev.read())
                    except BlockingIOError:
                        events = []
                    except OSError:  # device gone
                        return
                    for ev in events:
                        try:
                            self._handle_ff_event(ev, time.monotonic())
                        except Exception:
                            log.debug("uinput FF event failed", exc_info=True)
                nxt = self._emit_rumble(time.monotonic())
        except Exception:  # FF is best effort; never take the process down
            log.debug("uinput FF loop failed", exc_info=True)

    def _stop_ff(self) -> None:
        import os  # noqa: PLC0415
        import threading  # noqa: PLC0415

        self._closed = True
        if self._wake_w is not None:
            try:
                os.write(self._wake_w, b"x")
            except OSError:
                pass
        t = self._ff_thread
        if t is not None and t is not threading.current_thread():
            t.join(2 * self.FF_IDLE_WAIT)
        for fd in (self._wake_r, self._wake_w):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._wake_r = self._wake_w = None
        self._playing.clear()
        if self._sent != (0.0, 0.0) and self.on_rumble is not None:  # teardown stops the motors
            self._sent = (0.0, 0.0)
            try:
                self.on_rumble(self.slot, 0.0, 0.0)
            except Exception:
                pass

    def close(self) -> None:
        try:
            self.apply(PadState())
        except Exception:
            log.debug("uinput neutral state on close failed", exc_info=True)
        finally:
            try:
                self._stop_ff()  # wake + join the reader BEFORE the fd goes away
            finally:
                self.dev.close()


class UinputBackend(Backend):
    name = "uinput"
    description = "Linux uinput virtual Xbox-style gamepad"

    def __init__(self):
        if not sys.platform.startswith("linux"):
            raise BackendError("uinput backend only works on Linux")
        try:
            import evdev  # noqa: PLC0415
        except Exception as e:
            raise BackendError(f"python-evdev not installed ({e}). {EVDEV_INSTALL_HINT}") from e
        self.evdev = evdev
        # Probe /dev/uinput access now so `auto` can fall back cleanly.
        try:
            UinputPad(evdev, 0).dev.close()
        except Exception as e:
            raise BackendError(
                f"cannot open /dev/uinput ({e}). Try: sudo modprobe uinput and add your user "
                "to the 'input' group (or a udev rule granting access)."
            ) from e

    def open(self, slot, on_rumble=None):
        try:
            return UinputPad(self.evdev, slot, on_rumble)
        except Exception as e:
            raise BackendError(f"could not create uinput pad {slot}: {e}") from e


# ---------------------------------------------------------------- factory
BACKENDS = {"vigem": VigemBackend, "uinput": UinputBackend, "demo": DemoBackend}
CHOICES = ("auto", *BACKENDS)


def _make(name: str, pad_type: str) -> Backend:
    return BACKENDS[name](pad_type) if name == "vigem" else BACKENDS[name]()


def create_backend(name: str = "auto", pad_type: str = "auto") -> tuple[Backend, str | None]:
    """Return (backend, warning). `auto` never raises; explicit names raise BackendError.
    `pad_type` (auto|xbox|ds4) only matters for vigem."""
    name = (name or "auto").strip().lower()
    if name != "auto":
        if name not in BACKENDS:
            raise BackendError(f"unknown backend {name!r}; choose from {', '.join(CHOICES)}")
        return _make(name, pad_type), None

    preferred = "vigem" if sys.platform == "win32" else "uinput" if sys.platform.startswith("linux") else None
    if preferred:
        try:
            return _make(preferred, pad_type), None
        except BackendError as e:
            return DemoBackend(), (f"Games can't see a controller yet ({preferred}: {e}). "
                                   "Running in demo mode so you can still try it.")
    return DemoBackend(), (f"No virtual gamepad driver for {sys.platform} yet. "
                           "Running in demo mode so you can still try it.")


# ---------------------------------------------------------------- host-attached ("PC") controllers
STEAM_VIRTUAL_PAD = (0x28DE, 0x11FF)  # vendor/product of Steam Input's "Steam Virtual Gamepad"


def _linux_gamepads() -> list[str]:
    """Names of /dev/input gamepads (BTN_GAMEPAD/BTN_SOUTH) that are not our own uinput pads.
    Devices we may not open are skipped (needs the 'input' group, same as uinput)."""
    try:
        import evdev  # noqa: PLC0415
        from evdev import ecodes as e  # noqa: PLC0415
    except Exception:
        return []
    names: list[str] = []
    try:
        paths = evdev.list_devices()
    except Exception:
        return []
    for path in paths:
        try:
            dev = evdev.InputDevice(path)
        except Exception:
            continue
        try:
            name = dev.name or ""
            if name.startswith(UINPUT_NAME_PREFIX):
                continue
            info = getattr(dev, "info", None)
            if info is not None and (getattr(info, "vendor", 0), getattr(info, "product", 0)) == STEAM_VIRTUAL_PAD:
                continue  # Steam Input's virtual twin of another pad (maybe one of ours)
            keys = dev.capabilities().get(e.EV_KEY, [])
            if e.BTN_GAMEPAD in keys or e.BTN_SOUTH in keys:
                names.append(name or "Controller")
        except Exception:
            continue
        finally:
            try:
                dev.close()
            except Exception:
                pass
    return names


def make_host_detector(backend: Backend):
    """Return () -> list[str] of controllers attached to the host that are NOT ours.

    Windows: connected XInput pads minus our own virtual X360 pads that hold an index, read under
    the backend lock (names are generic). Linux: evdev scan by capability. Elsewhere: none."""
    if sys.platform == "win32":
        counter = getattr(backend, "pc_controller_count", None)
        probe = None if counter is not None else make_xinput_probe()

        def windows() -> list[str]:
            if counter is not None:
                n = counter()
            else:
                snap = _xinput_snapshot(probe)
                n = None if snap is None else max(0, snap[0] - backend.own_xinput_pads())
            return ["Xbox controller"] * (n or 0)

        return windows
    if sys.platform.startswith("linux"):
        return _linux_gamepads
    return list
