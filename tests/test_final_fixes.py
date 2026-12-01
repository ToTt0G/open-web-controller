"""Regression tests for the final review round (.owc-final-findings.json)."""

import errno
import socket
import ssl
import threading
import time

import pytest

from owc.backends import DemoBackend
from owc.server import ControllerHub, create_app, make_wsgi_server


class SlowPlug(DemoBackend):
    """Pad creation takes a while, like ViGEm's PnP enumeration or uinput's udev wait."""

    def __init__(self, delay=0.15):
        super().__init__()
        self.delay = delay

    def open(self, slot, on_rumble=None):
        time.sleep(self.delay)
        return super().open(slot, on_rumble)


def _run_staggered(fns, gap=0.03):
    threads = [threading.Thread(target=f) for f in fns]
    for t in threads:
        t.start()
        time.sleep(gap)
    for t in threads:
        t.join(5)


# ------------------------------------------------------------------ 1. simultaneous joins
def test_simultaneous_auto_joins_get_distinct_slots():
    hub = ControllerHub(SlowPlug())
    res = {}
    _run_staggered([lambda i=i: res.__setitem__(i, hub.assign_client(f"p{i}")) for i in range(4)])
    assert sorted(slot for slot, ok in res.values() if ok) == [1, 2, 3, 4]
    assert hub.status() == {"1": 1, "2": 1, "3": 1, "4": 1, "5": 0, "6": 0, "7": 0, "8": 0}
    assert hub.reserved == {}


def test_reclaim_races_with_auto_join():
    """After a restart phone A reclaims slot 1 while new phone C joins: C must not land on slot 1."""
    hub = ControllerHub(SlowPlug())
    res = {}
    _run_staggered([
        lambda: res.__setitem__("a", hub.assign_client("a", None, device="dev-a", wanted=1)),
        lambda: res.__setitem__("c", hub.assign_client("c", None, device="dev-c")),
    ])
    assert res["a"] == (1, True)
    assert res["c"] == (2, True)


def test_failed_pad_creation_releases_reservation():
    from tests.test_robustness import FlakyBackend

    hub = ControllerHub(FlakyBackend(fail={1}))
    assert hub.assign_client("p1", 1)[1] is False
    assert hub.reserved == {} and hub.next_free_slot() == 1


# ------------------------------------------------------------------ 2. phantom player
def test_sid_removed_while_pad_is_created_is_never_committed():
    backend = SlowPlug(delay=0.2)
    hub = ControllerHub(backend)
    t = threading.Thread(target=hub.assign_client, args=("gone",))
    t.start()
    time.sleep(0.05)
    hub.remove_client("gone")  # disconnect / same device reconnect while the pad is plugging in
    t.join(5)
    assert "gone" not in hub.assign
    assert hub.status() == {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}
    assert hub.pads == {}  # the pad nobody ended up on was unplugged
    assert hub.reserved == {}


def test_same_device_twice_during_pad_creation_leaves_no_phantom():
    backend = SlowPlug(delay=0.2)
    app, sio = create_app(backend)
    app.config["TESTING"] = True
    hub = app.extensions["owc_hub"]
    clients = []

    def connect():
        clients.append(sio.test_client(app, auth={"device": "same-phone"}))

    _run_staggered([connect, connect], gap=0.05)
    for c in clients:
        if c.is_connected():
            c.disconnect()
    assert hub.status() == {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}
    assert hub.assign == {} and hub.pads == {}


# ------------------------------------------------------------------ 3. TLS handshake off the accept loop
def test_idle_tcp_client_does_not_block_https(tmp_path):
    from tests.test_tls import make_pair

    cert_pem, key_pem = make_pair(name="localhost")
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    cert.write_bytes(cert_pem)
    key.write_bytes(key_pem)
    app, _ = create_app(DemoBackend())
    srv = make_wsgi_server(app, "127.0.0.1", 0, (str(cert), str(key)))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    idle = socket.create_connection(("127.0.0.1", port))  # never sends a ClientHello
    try:
        time.sleep(0.1)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", port), timeout=3) as raw, \
                ctx.wrap_socket(raw, server_hostname="localhost") as tls:
            tls.sendall(b"GET /status HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            assert tls.recv(64).startswith(b"HTTP/1.1 200")
    finally:
        idle.close()
        srv.shutdown()
        srv.server_close()


# ------------------------------------------------------------------ 4. bad --cert/--key
def test_custom_tls_with_mismatched_pair_reports_cert_error(tmp_path):
    from owc import net
    from tests.test_tls import make_pair

    (c1, _), (_, k2) = make_pair(), make_pair()
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    cert.write_bytes(c1)
    key.write_bytes(k2)
    plan = net.plan_tls("custom", str(tmp_path), "192.168.1.42", cert=str(cert), key=str(key))
    assert plan.mode == "http"
    assert any("does not belong" in w for w in plan.warnings)


def test_bind_port_pair_reraises_non_busy_errors():
    from owc.cli import bind_port_pair

    calls = []

    def make(app, host, port, ctx):
        calls.append(port)
        raise ssl.SSLError("bad key")

    with pytest.raises(ssl.SSLError):
        bind_port_pair(None, "127.0.0.1", 6000, make=make)
    assert calls == [6000]  # not retried as if the port were busy

    def busy(app, host, port, ctx):
        calls.append(port)
        if port < 6004:
            raise OSError(errno.EADDRINUSE, "in use")
        return object()

    calls.clear()
    assert bind_port_pair(None, "127.0.0.1", 6000, make=busy)[0] == 6004


def test_make_wsgi_server_raises_real_bind_error():
    app, _ = create_app(DemoBackend())
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    try:
        with pytest.raises(OSError) as ei:
            make_wsgi_server(app, "127.0.0.1", blocker.getsockname()[1])
        assert ei.value.errno == errno.EADDRINUSE
    finally:
        blocker.close()


# ------------------------------------------------------------------ 8. firewall hint covers the fallback
def test_firewall_hint_lists_fallback_port(tmp_path, monkeypatch, capsys):
    from owc import cli

    monkeypatch.setattr(cli.os, "name", "nt")
    cli._firewall_hint(5000, str(tmp_path), 5001)
    assert "localport=5000,5001" in capsys.readouterr().out
