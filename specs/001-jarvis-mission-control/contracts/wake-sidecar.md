# Contract: Wake sidecar (`hud/wake_sidecar.py`, port 8732)

Version 1.0.0. It binds to `127.0.0.1` only.

## Command line

| Command | What it does |
|---|---|
| `uv run --extra wake python hud/wake_sidecar.py` | Serves on :8732. If the models are missing, it downloads them first. |
| `uv run --extra wake python hud/wake_sidecar.py --download` | Fetches `hey_jarvis` and the feature models to `%LOCALAPPDATA%\jarvis-hud\models`, then exits. |
| `uv run --extra wake python hud/wake_sidecar.py --list-devices` | Prints the WASAPI input devices, then exits. |

## `GET /health`

```json
{"ok": true, "mic": "open" | "busy" | "none", "device": "Microphone (Realtek…)",
 "model": "hey_jarvis_v0.1", "threshold": 0.5, "cooldown_s": 2.0,
 "wakes": 3, "suppressed": 1, "since": "2026-12-02T11:00:00"}
```

`ok` is false when `mic` is not `open`. The start script uses `/health` as its health URL.

## `WS /events`

The Origin header must be one of the HUD's trusted origins. Any other origin is closed with code 1008.

- **Sidecar → HUD**: `{"type":"wake","score":0.91,"threshold":0.5,"t_detect":1764673200123.4}`
- **Sidecar → HUD**: `{"type":"status","mic":"open"|"busy"|"none"}` when the mic state changes.
- **HUD → sidecar**: `{"type":"speaking","on":true|false}`. While it is on, the effective threshold is `max(threshold, 0.85)`. It resets to off after 30 seconds without a refresh.
- **HUD → sidecar**: `{"type":"ping"}`, answered with `{"type":"pong"}`.

## Behaviour guarantees (each tested with a fake model and a fake stream)

1. Audio is processed in memory only, and no audio is written to disk or sent anywhere.
2. Within `cooldown_s` of a wake, no second wake is emitted.
3. A detection below the effective threshold is not emitted. A detection that only passes the base threshold while `speaking` is on is counted under `suppressed`.
4. The audio stream opens in shared mode (`exclusive=False`).
5. Every emitted wake and every suppressed detection is logged with its score, so false wakes can be counted (SC-008).
