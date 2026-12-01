# Protocol reference

Everything a phone does goes through one Socket.IO connection to the server on your PC. This page documents the messages and HTTP routes so you can write your own client, a bot for testing, or a new backend.

The source of truth is `owc/server.py`. Protocol version: Open Web Controller 2.1.

## Connecting

Connect a Socket.IO client (v4) to the server's default namespace, for example `http://192.168.1.42:5000`.

- A normal connection is a **player**. The server assigns it the emptiest player slot (1 to `players_max`, 8 by default; `--max-players` lowers it) and replies with `controller_assigned`.
- A player may send connect auth `{device: str, slot: 1..players_max}`, as in `io({auth: {device, slot}})`. `device` is a stable id for that phone (at most 64 characters, the controller keeps one in `localStorage`). A device that reconnects gets its previous slot back if nobody else is on it, and a stale socket of the same device is replaced in place: the new socket takes over the same virtual gamepad (the game never sees it unplugged), whatever the old socket held is released, and the old socket is disconnected. `slot` is only a hint, used when the server does not know the device (for example after a restart) and that slot is empty. Both fields are optional.
- A connection with the query string `?type=lobby` is a **lobby screen**. It gets no slot and is not counted as a player. Emit `join_lobby` after connecting to receive live input events.

Several phones may share a slot, when one picks an occupied slot with `select_controller` or when more phones than `players_max` are connected (the extra phone joins the least-used slot, lowest number first). Their inputs are merged: a button is held while any phone holds it, and each stick or trigger axis takes the value with the largest magnitude. When a phone disconnects, exactly what it was holding is released.

The Engine.IO heartbeat runs every 2 s with a 3 s timeout, so a dead phone is dropped within about 5 s. Before that, a phone that holds an input, sends nothing for 1.5 s and leaves a heartbeat unanswered for more than 1 s has its inputs released. Socket.IO clients answer heartbeats by themselves, so a healthy phone holding a stick still is never released. If the same connection recovers after such a release (a short Wi-Fi stall), the server sends it `resync` with its next `input` or `ping`, once per release, and the phone should re-send everything it still holds.

## Messages from the phone

### `input`

One event, four shapes, selected by `type`.

| `type` | Payload | Notes |
| --- | --- | --- |
| `button` | `{type: "button", button: KEY, pressed: bool}` | `KEY` is one of the names below |
| `stick` | `{type: "stick", stick: "left" \| "right", x: float, y: float}` | `x` and `y` from -1 to 1 in screen coordinates: negative `y` is up. `stick` defaults to `"left"` |
| `trigger` | `{type: "trigger", trigger: "left" \| "right", value: float}` | `value` from 0 to 1 |
| `batch` | `{type: "batch", inputs: [<button, stick or trigger payload>, ...]}` | Up to 16 items, applied strictly in order with one gamepad update. If the same button changes twice in one batch (a quick tap: press then release), the gamepad is updated between the two edges so the game sees the press. Invalid items, including a batch inside a batch, are dropped. Items after the 16th are ignored |

Button names:

| Name | Xbox input |
| --- | --- |
| `a` `b` `x` `y` | Face buttons |
| `up` `down` `left` `right` | D-pad |
| `lb` `rb` | Bumpers |
| `ls` `rs` | Stick clicks (L3, R3) |
| `start` `back` `guide` | Start, Back, Guide |

Triggers (LT, RT) are analog and use the `trigger` shape, not `button`.

The controller sends each button change at once as its own `input`, and collects the sticks and triggers that changed during one animation frame into a single `batch`. Single `stick` and `trigger` messages work just as well.

The server validates every payload. Numbers are clamped to their range. Unknown buttons, wrong types, `NaN` and anything else malformed are ignored silently. A bad message never disconnects the client or affects other players.

### `select_controller`

`{controller: 1..players_max}` moves the phone to another player slot. The server answers with `controller_assigned`. An invalid number keeps the current slot and returns `success: false`.

### `ping`

Emit with an acknowledgement callback. The server acks immediately with `{t: <server time in ms>}`. The controller measures the round trip to show its latency badge.

### `join_lobby`

Lobby screens only. Joins the room that receives `controller_input`.

## Messages from the server

| Event | Payload | Sent to |
| --- | --- | --- |
| `server_info` | `{version: str, backend: str, players_max: int}` | Each client on connect |
| `host_info` | `{players_max: int, pc_controllers: int, pc_controller_names: [str], pad_types: {"1": type\|null, ..., "<players_max>": type\|null}, display: {"1": int\|null, ...}}` | Each client (phones and lobby screens) on connect and on `join_lobby`; everyone whenever it changes |
| `controller_assigned` | `{controller: int, success: bool, backend: str, pad_type: type\|null, display: int\|null, auto_assigned?: bool, error?: str}` | The phone that connected or switched slot |
| `controller_status` | `{"1": n, ..., "<players_max>": n}` where `n` is the number of phones on that slot | Everyone, whenever it changes |
| `client_count` | `int`, the number of connected phones (lobby screens excluded) | Everyone, whenever it changes |
| `rumble` | `{controller: int, large: float, small: float}` with motor strengths from 0 to 1 | The phones on that slot |
| `controller_input` | `{controller: int, input: <validated input payload>}` | Lobby screens |
| `resync` | none | A phone whose held inputs were released by the input lease and that is talking again |

`type` is the kind of virtual gamepad that is plugged in for a slot: `"xbox"` (Windows, virtual Xbox 360), `"ds4"` (Windows, virtual DualShock 4), `"uinput"` (Linux, Xbox-style) or `"demo"`; `null` when the slot has no gamepad right now. On Windows (`--pad-type auto`, the default) a new gamepad is an Xbox 360 pad while XInput has a free user index, counting real Xbox controllers and our own pads (XInput has 4 in total), and a DualShock 4 after that. Steam (with PlayStation configuration support), SDL games and most emulators see all of them; games that only speak XInput see at most 4 controllers in total. `--pad-type xbox` or `ds4` forces one type.

`pc_controllers` is the number of game controllers attached to the PC itself that are not Open Web Controller's (Windows: connected XInput controllers minus ours; Linux: `/dev/input` gamepads, when python-evdev can read them; `--pc-controllers N` overrides detection). It is 0 to 8. The server checks every 3 s and sends `host_info` when the number changes. `pc_controller_names` has one entry per controller (generic names on Windows).

`display` is the player number to show for each slot, `null` when the slot has no gamepad. The server picks it when the slot's gamepad is created and keeps it until the slot empties, so PC controllers coming and going never renumber live players. On Windows an Xbox 360 pad gets the XInput user index it appeared at, plus one: the order games that use XInput see. Other pads (DualShock 4, Linux, demo) get a best guess: `pc_controllers` at that moment, plus the live slots before it, plus one, moved past any number already in use. Clients from older servers without `display` show slot `n` as `pc_controllers + n`. The server keeps slots 1..`players_max`.

`success: false` in `controller_assigned` means the virtual gamepad for that slot could not be created (for example the driver is missing). `error` carries the reason.

`rumble` is sent when the game drives the virtual gamepad's force feedback. It is available with the `vigem` backend.

On `resync` a client re-sends a reliable snapshot of every control that is still non-neutral: each held button as `{type: "button", pressed: true}`, plus its current sticks and triggers (a `batch` is fine). Clients that ignore `resync` keep working, but a control held through the stall stays released until it changes.

Once the server is shutting down (`POST /shutdown`), it creates no new gamepads: new connections get `controller_assigned` with `success: false` and inputs are ignored.

`controller_input` always carries a single `button`, `stick` or `trigger` payload: a batch is echoed item by item. The echo is limited to about 60 per second per slot, each slot on its own timer. Stick and trigger values keep only the latest one, button changes are all delivered in order.

## HTTP routes

| Route | Description |
| --- | --- |
| `GET /` | The controller |
| `GET /lobby` | The lobby for the TV |
| `GET /setup` | Install help and certificate options |
| `GET /offline` | Offline fallback page used by the service worker |
| `GET /status` | JSON status, see below |
| `GET /manifest.json`, `GET /sw.js` | PWA manifest and service worker |
| `GET /lobby/qr-join.png` | QR code for the join URL |
| `GET /lobby/qr-fallback.png` | QR code for the plain-HTTP fallback URL (404 when there is none) |
| `GET /lobby/qr-cert.png` | QR code for the setup page |
| `GET /setup/ca.pem` | The mkcert root certificate, if mkcert is installed on the PC |
| `POST /shutdown` | Stops the server. Only accepted from the PC itself (localhost) |

### `/status`

```json
{
  "running": true,
  "version": "2.1.0",
  "backend": "vigem",
  "controller_connected": true,
  "controllers": {"1": 1, "2": 1, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0},
  "clients": 2,
  "players_max": 8,
  "pc_controllers": 3,
  "pc_controller_names": ["Xbox controller", "Xbox controller", "Xbox controller"],
  "pad_types": {"1": "xbox", "2": "ds4", "3": null, "4": null, "5": null, "6": null, "7": null, "8": null},
  "display": {"1": 4, "2": 5, "3": null, "4": null, "5": null, "6": null, "7": null, "8": null},
  "join_url": "https://192-168-1-42.local-ip.sh:5000",
  "fallback_url": "http://192.168.1.42:5001",
  "tls_mode": "trusted",
  "secure_join": true
}
```

`tls_mode` is `trusted`, `http`, `selfsigned` or `custom`. `fallback_url` is `null` when the server already runs on plain HTTP.

## A minimal client

```python
import threading

import socketio  # pip install "python-socketio[client]"

sio = socketio.Client()
assigned = threading.Event()


@sio.on("controller_assigned")
def on_assigned(data):
    print("I am player", data["controller"])
    assigned.set()  # don't emit from here: the connection is not ready yet


# auth is optional: a stable device id gets its slot back after a reconnect
sio.connect("http://127.0.0.1:5000", auth={"device": "my-test-bot", "slot": 1}, transports=["websocket"])
assigned.wait(timeout=5)

sio.emit("input", {"type": "button", "button": "a", "pressed": True})
sio.emit("input", {"type": "batch", "inputs": [
    {"type": "stick", "stick": "left", "x": 1.0, "y": 0.0},
    {"type": "trigger", "trigger": "right", "value": 0.5},
]})
sio.sleep(0.5)
sio.emit("input", {"type": "button", "button": "a", "pressed": False})
sio.sleep(0.2)
sio.disconnect()
```

Run the server with `python app.py --backend demo --tls http -v` and watch the lobby react. The console prints `[demo] pad 1 buttons: a` and then `-`.

The server sends `controller_assigned` while the connection is still being set up. python-socketio runs the handler right away, so an `emit` from inside it fails with `BadNamespaceError`. Emit after `connect()` has returned, as above. The browser client does not have this problem.
