import pytest

from owc import __version__
from owc.backends import DemoBackend, PadState, create_backend, to_int16, to_u8
from owc.server import create_app, parse_slot, sanitize_input


@pytest.fixture
def env():
    backend = DemoBackend()
    app, sio = create_app(backend, port=5000, https=False, public_ip="10.0.0.2")
    app.config["TESTING"] = True
    clients = []

    def connect(**query):
        qs = "&".join(f"{k}={v}" for k, v in query.items())
        c = sio.test_client(app, query_string=qs or None)
        clients.append(c)
        return c

    yield app, sio, backend, connect
    for c in clients:
        if c.is_connected():
            c.disconnect()


def events(client, name):
    return [r["args"][0] for r in client.get_received() if r["name"] == name]


def received(client):
    out = {}
    for r in client.get_received():
        out.setdefault(r["name"], []).append(r["args"][0] if r["args"] else None)
    return out


def pad(backend, slot) -> PadState:
    return backend.pads[slot].state


def test_connect_auto_assigns_and_sends_server_info(env):
    app, sio, backend, connect = env
    c1 = connect()
    got = received(c1)
    assert got["server_info"][0] == {"version": __version__, "backend": "demo", "players_max": 8}
    assert got["controller_assigned"][0]["controller"] == 1
    assert got["controller_assigned"][0]["success"] is True
    assert got["controller_assigned"][0]["auto_assigned"] is True
    c2 = connect()
    assert events(c2, "controller_assigned")[0]["controller"] == 2


def test_lobby_is_not_a_player(env):
    app, sio, backend, connect = env
    lobby = connect(type="lobby")
    lobby.emit("join_lobby")
    got = received(lobby)
    assert "controller_assigned" not in got
    assert got["client_count"][-1] == 0
    # lobby sending player events must be ignored
    lobby.emit("select_controller", {"controller": 3})
    lobby.emit("input", {"type": "button", "button": "a", "pressed": True})
    assert backend.pads == {}


@pytest.mark.parametrize("payload", [None, {}, {"controller": None}, {"controller": "abc"},
                                     {"controller": 9}, {"controller": 0}, {"controller": True},
                                     {"controller": [1]}, "x", 42])
def test_select_controller_bad_payload_keeps_slot(env, payload):
    app, sio, backend, connect = env
    c = connect()
    c.get_received()
    c.emit("select_controller", payload)
    reply = events(c, "controller_assigned")[-1]
    assert reply["success"] is False
    assert reply["controller"] == 1
    assert c.is_connected()


def test_select_controller_moves_and_releases_old_pad(env):
    app, sio, backend, connect = env
    c = connect()
    c.emit("input", {"type": "button", "button": "a", "pressed": True})
    assert "a" in pad(backend, 1).buttons
    c.emit("select_controller", {"controller": "3"})
    assert events(c, "controller_assigned")[-1]["controller"] == 3
    hub = app.extensions["owc_hub"]
    assert 1 not in hub.pads and 3 in hub.pads
    assert hub.status() == {"1": 0, "2": 0, "3": 1, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0}
    assert pad(backend, 3).buttons == frozenset()


@pytest.mark.parametrize("payload", [
    None, "a", 1, [], {"type": "nope"},
    {"type": "button", "button": 5, "pressed": True},
    {"type": "button", "button": "z", "pressed": True},
    {"type": "button", "button": "a", "pressed": "yes"},
    {"type": "stick", "x": "1", "y": 0},
    {"type": "stick", "x": None, "y": 0},
    {"type": "stick", "x": float("nan"), "y": 0},
    {"type": "stick", "stick": "middle", "x": 0, "y": 0},
    {"type": "trigger", "trigger": "left", "value": "full"},
    {"type": "trigger", "trigger": "up", "value": 1},
])
def test_bad_input_is_ignored(env, payload):
    app, sio, backend, connect = env
    c = connect()
    c.emit("input", payload)
    assert c.is_connected()
    assert pad(backend, 1) == PadState()


def test_inputs_reach_backend(env):
    app, sio, backend, connect = env
    c = connect()
    c.emit("input", {"type": "button", "button": "LB", "pressed": True})
    c.emit("input", {"type": "button", "button": "rs", "pressed": True})
    c.emit("input", {"type": "stick", "stick": "right", "x": 0.5, "y": -2})
    c.emit("input", {"type": "stick", "x": -1, "y": 1})  # default stick is left
    c.emit("input", {"type": "trigger", "trigger": "left", "value": 0.25})
    c.emit("input", {"type": "trigger", "trigger": "right", "value": 7})
    s = pad(backend, 1)
    assert s.buttons == {"lb", "rs"}
    assert (s.rx, s.ry) == (0.5, -1.0)
    assert (s.lx, s.ly) == (-1.0, 1.0)
    assert (s.lt, s.rt) == (0.25, 1.0)


def test_lobby_receives_sanitized_input(env):
    app, sio, backend, connect = env
    lobby = connect(type="lobby")
    lobby.emit("join_lobby")
    c = connect()
    lobby.get_received()
    c.emit("input", {"type": "stick", "x": 3, "y": 0, "evil": "<script>"})
    msgs = events(lobby, "controller_input")
    assert msgs == [{"controller": 1, "input": {"type": "stick", "stick": "left", "x": 1.0, "y": 0.0}}]


def test_disconnect_releases_held_inputs_on_shared_slot(env):
    app, sio, backend, connect = env
    a = connect()
    b = connect()
    b.emit("select_controller", {"controller": 1})
    a.emit("input", {"type": "button", "button": "a", "pressed": True})
    a.emit("input", {"type": "stick", "x": 1, "y": 0})
    b.emit("input", {"type": "button", "button": "b", "pressed": True})
    assert pad(backend, 1).buttons == {"a", "b"}
    a.disconnect()
    s = pad(backend, 1)
    assert s.buttons == {"b"} and s.lx == 0.0
    b.disconnect()
    assert app.extensions["owc_hub"].pads == {}


def test_ping_ack(env):
    app, sio, backend, connect = env
    c = connect()
    ack = c.emit("ping", callback=True)
    assert isinstance(ack["t"], int) and ack["t"] > 0


def test_rumble_forwarded_to_slot(env):
    app, sio, backend, connect = env
    a = connect()
    b = connect()  # slot 2
    a.get_received()
    b.get_received()
    hub = app.extensions["owc_hub"]
    hub.on_rumble(1, 1.0, 0.5)
    assert events(a, "rumble") == [{"controller": 1, "large": 1.0, "small": 0.5}]
    assert events(b, "rumble") == []


def test_status_and_pages(env):
    app, sio, backend, connect = env
    connect()
    http = app.test_client()
    data = http.get("/status").get_json()
    assert data["version"] == __version__
    assert data["backend"] == "demo"
    assert data["controllers"]["1"] == 1
    assert data["clients"] == 1
    for path in ("/", "/lobby", "/setup", "/offline", "/manifest.json", "/sw.js", "/lobby/qr-join.png"):
        assert http.get(path).status_code == 200, path
    assert b"http://10.0.0.2:5000" in http.get("/lobby").data
    assert http.post("/shutdown", environ_base={"REMOTE_ADDR": "10.0.0.9"}).status_code == 403


def test_helpers():
    assert to_int16(1) == 32767 and to_int16(-1) == -32767 and to_int16(5) == 32767
    assert to_u8(0.5) == 128 and to_u8(-1) == 0
    assert parse_slot({"controller": 2.0}) == 2
    assert sanitize_input({"type": "button", "button": "a", "pressed": 1})["pressed"] is True


def test_auto_backend_never_raises():
    backend, _warning = create_backend("auto")
    assert backend.name in ("demo", "uinput", "vigem")
