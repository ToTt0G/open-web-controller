"""Regressions from the second independent review (lease resync, reclaim, lobby throttle,
TLS chain, shutdown, batched taps, uinput rumble teardown)."""

import datetime as dt
import os
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from owc import net
from owc.backends import DemoBackend, DemoPad, UinputPad
from owc.server import LobbyFanout, create_app

PRESS = {"type": "button", "button": "a", "pressed": True}
RELEASE = {**PRESS, "pressed": False}


class TrackingBackend(DemoBackend):
    def __init__(self, slow_slot=None):
        super().__init__()
        self.changes = []
        self.slow_slot = slow_slot
        self.block = threading.Event()
        backend = self

        class Pad(DemoPad):
            def apply(self, state):
                if self.slot == backend.slow_slot and backend.block.is_set() and not state.buttons:
                    time.sleep(0.65)
                super().apply(state)

            def close(self):
                backend.changes.append(("close", self.slot))

        self.Pad = Pad

    def open(self, slot, on_rumble=None):
        self.changes.append(("open", slot))
        self.pads[slot] = self.Pad(slot)
        return self.pads[slot]


def names(client):
    return [m["name"] for m in client.get_received()]


# ---------------------------------------------------------------- 1. lease expiry -> resync
def test_expired_client_gets_resync_on_next_ping_and_input():
    backend = TrackingBackend()
    app, sio = create_app(backend)
    hub, sweep = app.extensions["owc_hub"], app.extensions["owc_sweep_leases"]
    c = sio.test_client(app)
    c.emit("input", PRESS)
    sid = next(iter(hub.assign))
    c.get_received()
    assert sweep(now=time.monotonic() + 10, overdue=lambda *_: True) == [sid]
    assert backend.pads[1].state.buttons == frozenset()
    # The same socket recovers and only pings: the server asks it to re-send what is held.
    c.emit("ping", callback=True)
    assert names(c).count("resync") == 1
    c.emit("ping", callback=True)
    assert "resync" not in names(c)  # once per expiry
    # Expire again; this time the first thing it sends is an input.
    c.emit("input", PRESS)
    sweep(now=time.monotonic() + 10, overdue=lambda *_: True)
    c.emit("input", {"type": "stick", "stick": "left", "x": 0.5, "y": 0})
    assert "resync" in names(c)
    c.emit("input", PRESS)  # the client's snapshot restores the held button
    assert backend.pads[1].state.buttons == frozenset({"a"})


def test_fresh_input_racing_the_sweep_is_not_wiped():
    backend = TrackingBackend()
    app, _ = create_app(backend)
    hub, sweep = app.extensions["owc_hub"], app.extensions["owc_sweep_leases"]
    hub.assign_client("p", 1)
    hub.apply_input("p", PRESS)

    def overdue(sid, _now):  # a fresh press lands between the eligibility check and the release
        hub.apply_input(sid, {"type": "button", "button": "b", "pressed": True})
        return True

    assert sweep(now=time.monotonic() + 10, overdue=overdue) == []
    assert backend.pads[1].state.buttons == frozenset({"a", "b"})
    assert "p" not in hub.expired


def test_slow_release_on_one_slot_does_not_delay_another():
    backend = TrackingBackend(slow_slot=1)
    app, _ = create_app(backend)
    hub, sweep = app.extensions["owc_hub"], app.extensions["owc_sweep_leases"]
    for n in (1, 2):
        hub.assign_client(str(n), n)
        hub.apply_input(str(n), PRESS)
    backend.block.set()
    t0 = time.monotonic()
    t = threading.Thread(target=sweep, kwargs={"now": t0 + 10, "overdue": lambda *_: True})
    t.start()
    while backend.pads[2].state.buttons and t.is_alive():
        time.sleep(0.001)
    assert time.monotonic() - t0 < 0.3
    t.join()
    assert not backend.pads[1].state.buttons


# ---------------------------------------------------------------- 3. reclaim keeps the pad
def test_same_device_reconnect_keeps_the_pad_plugged_in():
    backend = TrackingBackend()
    app, sio = create_app(backend, input_lease=None)
    old = sio.test_client(app, auth={"device": "phone-1"})
    old.emit("input", PRESS)
    pad = backend.pads[1]
    new = sio.test_client(app, auth={"device": "phone-1"})
    assert backend.changes == [("open", 1)]  # no close/open: the game never sees an unplug
    assert backend.pads[1] is pad
    assert pad.state.buttons == frozenset()  # what the stale socket held is released
    assert new.is_connected() and not old.is_connected()
    assigned = [m["args"][0] for m in new.get_received() if m["name"] == "controller_assigned"]
    assert assigned[-1]["controller"] == 1 and assigned[-1]["success"]
    hub = app.extensions["owc_hub"]
    assert hub.status()["1"] == 1
    new.emit("input", PRESS)
    assert pad.state.buttons == frozenset({"a"})


# ---------------------------------------------------------------- 4. lobby throttle per slot
def test_lobby_throttle_flushes_each_slot_on_its_own_deadline():
    emissions = []
    hz = 20.0  # 50 ms windows: wide enough to be robust on a loaded CI runner
    fanout = LobbyFanout(lambda slot, p: emissions.append((slot, time.monotonic(), p)), hz=hz)
    start = time.monotonic()
    # Slot 1 opens its window at 0 ms, slot 2 at 25 ms; both keep sending.
    for t, slot in ((0, 1), (0.025, 2), (0.030, 1), (0.035, 2), (0.040, 1), (0.055, 2), (0.060, 1)):
        time.sleep(max(0.0, start + t - time.monotonic()))
        fanout.push(slot, {"type": "stick", "stick": "left", "x": t, "y": 0})
    time.sleep(0.2)
    for slot in (1, 2):
        times = [t for s, t, _ in emissions if s == slot]
        assert len(times) >= 2
        gaps = [b - a for a, b in zip(times, times[1:])]
        assert min(gaps) >= 0.9 / hz, (slot, gaps)
    # latest value wins per slot
    assert [p["x"] for s, _, p in emissions if s == 1][-1] == 0.060
    assert [p["x"] for s, _, p in emissions if s == 2][-1] == 0.055


# ---------------------------------------------------------------- 7. shutdown blocks new pads
def test_shutdown_blocks_assignment_and_input():
    backend = TrackingBackend()
    app, sio = create_app(backend, input_lease=None)
    hub = app.extensions["owc_hub"]
    c = sio.test_client(app)
    hub.close_all()
    assert ("close", 1) in backend.changes
    c.emit("input", PRESS)
    c.emit("select_controller", {"controller": 2})
    late = sio.test_client(app)
    assert backend.changes.count(("open", 1)) == 1 and ("open", 2) not in backend.changes
    assert not hub.pads
    assigned = [m["args"][0] for m in late.get_received() if m["name"] == "controller_assigned"]
    assert assigned and not assigned[-1]["success"]


# ---------------------------------------------------------------- 8. batched tap reaches the pad
def test_batched_tap_reaches_the_backend():
    backend = TrackingBackend()
    app, sio = create_app(backend, input_lease=None)
    c = sio.test_client(app)
    c.emit("input", {"type": "batch", "inputs": [PRESS, RELEASE]})
    seen = [s.buttons for s in backend.pads[1].history]
    assert frozenset({"a"}) in seen and seen[-1] == frozenset()


def test_batch_without_repeated_edges_is_one_update():
    backend = TrackingBackend()
    app, sio = create_app(backend, input_lease=None)
    c = sio.test_client(app)
    n = len(backend.pads[1].history)
    c.emit("input", {"type": "batch", "inputs": [PRESS, {"type": "button", "button": "b", "pressed": True},
                                                  {"type": "stick", "stick": "left", "x": 1, "y": 0}]})
    assert len(backend.pads[1].history) == n + 1


# ---------------------------------------------------------------- 6. TLS chain is verified
def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(subject, issuer, pub, sign_key, *, ca, san=None):
    now = dt.datetime.now(dt.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(_name(subject)).issuer_name(_name(issuer)).public_key(pub)
         .serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=60))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
         # Python 3.13's default context is X509-strict: real CA chains carry these, so ours must too.
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(pub), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(sign_key.public_key()), critical=False))
    if ca:
        b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                          content_commitment=False, key_encipherment=False,
                                          data_encipherment=False, key_agreement=False,
                                          encipher_only=False, decipher_only=False), critical=True)
    if san:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
    return b.sign(sign_key, hashes.SHA256())


def make_chain(tmp_path):
    """root -> intermediate -> *.local-ip.sh leaf. Returns (root_file, leaf_pem, full_chain_pem, key_pem)."""
    root_k, int_k, leaf_k = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    root = _cert("Test Root", "Test Root", root_k.public_key(), root_k, ca=True)
    inter = _cert("Test Intermediate", "Test Root", int_k.public_key(), root_k, ca=True)
    leaf = _cert("*.local-ip.sh", "Test Intermediate", leaf_k.public_key(), int_k, ca=False, san="*.local-ip.sh")
    pem = serialization.Encoding.PEM
    root_file = tmp_path / "root.pem"
    root_file.write_bytes(root.public_bytes(pem))
    key_pem = leaf_k.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return str(root_file), leaf.public_bytes(pem), leaf.public_bytes(pem) + inter.public_bytes(pem), key_pem


def test_verify_trusted_chain_rejects_leaf_only(tmp_path):
    root, leaf, full, key = make_chain(tmp_path)
    for name, data in (("leaf.pem", leaf), ("full.pem", full), ("k.key", key)):
        (tmp_path / name).write_bytes(data)
    host = net.localip_hostname("192.168.1.42")
    assert net.verify_trusted_chain(str(tmp_path / "leaf.pem"), str(tmp_path / "k.key"), host, cafile=root)
    assert net.verify_trusted_chain(str(tmp_path / "full.pem"), str(tmp_path / "k.key"), host, cafile=root) is None
    assert net.verify_trusted_chain(str(tmp_path / "full.pem"), str(tmp_path / "k.key"), "evil.example", cafile=root)


def _fetcher(cert_pem, key_pem, calls):
    def fetch(url, timeout):
        calls.append(url)
        return cert_pem if url.endswith(".pem") else key_pem
    return fetch


def test_leaf_only_cache_is_redownloaded_then_trusted(tmp_path):
    root, leaf, full, key = make_chain(tmp_path)
    cache = tmp_path / "certs" / "local-ip.sh"
    cache.mkdir(parents=True)
    (cache / "server.pem").write_bytes(leaf)  # a fresh but leaf-only cache
    (cache / "server.key").write_bytes(key)
    calls = []

    def verify(c, k, h):
        return net.verify_trusted_chain(c, k, h, cafile=root)

    plan = net.plan_tls("auto", str(tmp_path / "certs"), "192.168.1.42", fetch=_fetcher(full, key, calls),
                        resolver=lambda *a: True, verify=verify)
    assert plan.mode == "trusted" and len(calls) == 2
    assert (cache / "server.pem").read_bytes() == full  # the full chain is what gets cached


def test_untrusted_after_redownload_falls_back_to_http(tmp_path):
    root, leaf, _full, key = make_chain(tmp_path)
    calls = []
    plan = net.plan_tls("auto", str(tmp_path / "certs"), "192.168.1.42", fetch=_fetcher(leaf, key, calls),
                        resolver=lambda *a: True,
                        verify=lambda c, k, h: net.verify_trusted_chain(c, k, h, cafile=root))
    assert plan.mode == "http" and not plan.https
    assert len(calls) == 4  # first download + exactly one re-download
    assert "would not be trusted" in plan.warnings[0]


# ---------------------------------------------------------------- 5. uinput rumble reader
class FakeFFDevice:
    """Looks like evdev's UInput to the FF loop: a real fd for select() plus queued events."""

    def __init__(self, replay_ms=(0, 50)):
        self.r, self.w = os.pipe()
        self.queue = []
        self.closed = False
        self.replay = SimpleNamespace(delay=replay_ms[0], length=replay_ms[1])

    def fileno(self):
        return self.r

    def push(self, *events):
        self.queue.extend(events)
        os.write(self.w, b"e")

    def read(self):
        os.read(self.r, 64)
        out, self.queue = self.queue, []
        return out

    def begin_upload(self, _v):
        rumble = SimpleNamespace(strong_magnitude=65535, weak_magnitude=16384)
        effect = SimpleNamespace(id=3, replay=self.replay, u=SimpleNamespace(ff_rumble_effect=rumble))
        return SimpleNamespace(effect=effect)

    def end_upload(self, _up):
        pass

    def write(self, *a):
        pass

    def syn(self):
        pass

    def close(self):
        self.closed = True
        for fd in (self.r, self.w):
            os.close(fd)


def make_ff_pad(dev, calls):
    pad = UinputPad.__new__(UinputPad)
    pad.e = SimpleNamespace(EV_UINPUT=257, UI_FF_UPLOAD=1, UI_FF_ERASE=2, EV_FF=21)
    pad.dev, pad.slot, pad.last = dev, 1, {}
    pad.events_for = lambda s: []
    pad.on_rumble = lambda *a: calls.append((time.monotonic(), a[1:]))
    pad._init_ff()
    pad._start_ff()
    return pad


@pytest.mark.skipif(sys.platform == "win32", reason="uinput is Linux-only (select() on pipes)")
def test_uinput_rumble_honours_replay_length_and_close_joins_reader():
    calls = []
    dev = FakeFFDevice(replay_ms=(0, 50))
    pad = make_ff_pad(dev, calls)
    t0 = time.monotonic()
    dev.push(SimpleNamespace(type=257, code=1, value=7), SimpleNamespace(type=21, code=3, value=1))
    time.sleep(0.2)
    levels = [a for _, a in calls]
    assert levels[0] == (1.0, 16384 / 65535.0) and levels[-1] == (0.0, 0.0)
    assert 0.03 <= calls[-1][0] - t0 <= 0.18  # stopped by its 50 ms length, not by a stop event
    thread = pad._ff_thread
    pad.close()
    assert not thread.is_alive() and dev.closed


@pytest.mark.skipif(sys.platform == "win32", reason="uinput is Linux-only (select() on pipes)")
def test_uinput_close_stops_an_endless_effect():
    calls = []
    dev = FakeFFDevice(replay_ms=(0, 0))  # length 0 = until stopped
    pad = make_ff_pad(dev, calls)
    dev.push(SimpleNamespace(type=257, code=1, value=7), SimpleNamespace(type=21, code=3, value=1))
    time.sleep(0.05)
    assert calls and calls[-1][1][0] == 1.0
    pad.close()
    assert calls[-1][1] == (0.0, 0.0)
    assert not pad._ff_thread.is_alive()
