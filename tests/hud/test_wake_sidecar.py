"""Tests for hud/wake_sidecar.py: the pure detector, /health and /events."""

from __future__ import annotations

import builtins
import logging
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from hud import wake_sidecar as ws
from openjarvis.server.act_routes import TRUSTED_ORIGINS

GOOD_ORIGIN = "http://127.0.0.1:8000"
FRAME = np.zeros(ws.FRAME_SAMPLES, dtype=np.int16)


class FakeClock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, s: float) -> None:
        self.t += s


def make_detector(scores, clock=None, **kw):
    it = iter(scores)
    clock = clock or FakeClock()
    det = ws.WakeDetector(
        lambda frame: next(it), clock=clock, wall_clock=lambda: 1764673200.123, **kw
    )
    return det, clock


# --- the pure detector ------------------------------------------------------


def test_frame_size_is_1280_int16_samples():
    assert ws.FRAME_SAMPLES == 1280
    assert ws.SAMPLE_RATE == 16000
    det, _ = make_detector([0.9])
    with pytest.raises(ValueError):
        det.process(np.zeros(640, dtype=np.int16))
    with pytest.raises(ValueError):
        det.process(np.zeros(1280, dtype=np.float32))


def test_score_over_threshold_emits_one_wake():
    det, _ = make_detector([0.1, 0.2, 0.91, 0.1])
    events = [det.process(FRAME) for _ in range(4)]
    assert [e is not None for e in events] == [False, False, True, False]
    ev = events[2]
    assert ev.score == pytest.approx(0.91)
    assert ev.threshold == 0.5
    assert ev.t_detect == pytest.approx(1764673200123.0)
    assert det.wakes == 1
    assert ev.message()["type"] == "wake"
    assert set(ev.message()) == {"type", "score", "threshold", "t_detect"}


def test_second_wake_inside_cooldown_is_not_emitted():
    det, clock = make_detector([0.9, 0.95, 0.95], cooldown_s=2.0)
    assert det.process(FRAME) is not None
    clock.advance(1.0)
    assert det.process(FRAME) is None
    clock.advance(1.5)  # 2.5 s after the first wake
    assert det.process(FRAME) is not None
    assert det.wakes == 2


def test_speaking_raises_threshold_and_counts_suppressed(caplog):
    det, _ = make_detector([0.6, 0.9, 0.6], cooldown_s=0.0)
    det.set_speaking(True)
    assert det.effective_threshold() == 0.85
    with caplog.at_level(logging.INFO, logger="jarvis-wake"):
        assert det.process(FRAME) is None  # 0.6 is under 0.85
        assert det.suppressed == 1
        assert any(
            "suppressed" in r.getMessage() and "0.60" in r.getMessage()
            for r in caplog.records
        )
        ev = det.process(FRAME)  # 0.9 clears 0.85
        assert ev is not None and ev.threshold == 0.85
    det.set_speaking(False)
    assert det.effective_threshold() == 0.5
    assert det.process(FRAME) is not None  # 0.6 is fine again
    assert det.suppressed == 1


def test_higher_base_threshold_is_kept_while_speaking():
    det, _ = make_detector([], threshold=0.95)
    det.set_speaking(True)
    assert det.effective_threshold() == 0.95


def test_speaking_clears_after_30s_without_refresh():
    clock = FakeClock()
    det, _ = make_detector([0.6], clock=clock)
    det.set_speaking(True)
    clock.advance(29.0)
    assert det.speaking is True
    clock.advance(1.5)
    assert det.speaking is False
    assert det.effective_threshold() == 0.5
    assert det.process(FRAME) is not None


def test_speaking_refresh_extends_the_window():
    clock = FakeClock()
    det, _ = make_detector([], clock=clock)
    det.set_speaking(True)
    clock.advance(20)
    det.set_speaking(True)
    clock.advance(20)
    assert det.speaking is True


def test_wake_is_logged_with_score(caplog):
    det, _ = make_detector([0.77])
    with caplog.at_level(logging.INFO, logger="jarvis-wake"):
        det.process(FRAME)
    assert any(
        "wake" in r.getMessage() and "0.77" in r.getMessage() for r in caplog.records
    )


def test_nothing_writes_audio_to_disk(monkeypatch):
    calls = []
    real_open = builtins.open

    def spy(*a, **k):
        calls.append(a)
        return real_open(*a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    try:
        import soundfile

        monkeypatch.setattr(soundfile, "write", lambda *a, **k: calls.append(("sf", a)))
    except ImportError:
        pass
    det, _ = make_detector([0.1, 0.9, 0.2, 0.9], cooldown_s=0.0)
    det.set_speaking(True)
    for _ in range(4):
        det.process(FRAME)
    assert calls == []
    monkeypatch.undo()
    with real_open(ws.__file__, encoding="utf-8") as fh:
        src = fh.read()
    for banned in ("import wave", "soundfile", "wavfile", "tempfile", ".tobytes()"):
        assert banned not in src


# --- the stream -------------------------------------------------------------


class FakeSD:
    """Just enough of sounddevice for open_stream and find_input_device."""

    class PortAudioError(Exception):
        pass

    def __init__(self, default=24, fail=None):
        self._devices = {
            3: {"name": "Microphone (MME)", "max_input_channels": 2, "hostapi": 0},
            24: {
                "name": "Microphone (Logi C270 HD WebCam)",
                "max_input_channels": 1,
                "hostapi": 1,
            },
            25: {"name": "Headset Mic (USB)", "max_input_channels": 1, "hostapi": 1},
            26: {"name": "Speakers", "max_input_channels": 0, "hostapi": 1},
        }
        self._default = default
        self._fail = fail
        self.opened = None

    def query_hostapis(self):
        return (
            {"name": "MME", "devices": [3], "default_input_device": 3},
            {
                "name": "Windows WASAPI",
                "devices": [24, 25, 26],
                "default_input_device": self._default,
            },
        )

    def query_devices(self, index=None):
        if index is None:
            return [self._devices[i] for i in sorted(self._devices)]
        return self._devices[index]

    def WasapiSettings(self, **kw):  # noqa: N802
        return SimpleNamespace(kind="wasapi", **kw)

    def InputStream(self, **kw):  # noqa: N802
        if self._fail:
            raise self._fail
        self.opened = kw
        return SimpleNamespace(
            start=lambda: None, stop=lambda: None, close=lambda: None
        )


def test_stream_opens_wasapi_shared_16k_mono_int16_1280():
    sd = FakeSD()
    ws.open_stream(sd, lambda *a: None, device_hint="")
    kw = sd.opened
    assert kw["device"] == 24
    assert kw["samplerate"] == 16000
    assert kw["channels"] == 1
    assert kw["dtype"] == "int16"
    assert kw["blocksize"] == 1280
    assert kw["extra_settings"].exclusive is False
    assert kw["extra_settings"].auto_convert is True


def test_device_hint_matches_name_substring_on_wasapi_only():
    sd = FakeSD()
    assert ws.find_input_device(sd, "headset") == (25, "Headset Mic (USB)")
    assert ws.find_input_device(sd, "") == (24, "Microphone (Logi C270 HD WebCam)")
    with pytest.raises(ws.NoMicError):
        ws.find_input_device(sd, "no such mic")  # the MME device must not match
    with pytest.raises(ws.NoMicError):
        ws.find_input_device(FakeSD(default=-1), "")


def test_portaudio_failure_is_reported_as_busy():
    sd = FakeSD(fail=FakeSD.PortAudioError("device in use"))
    with pytest.raises(ws.MicBusyError):
        ws.open_stream(sd, lambda *a: None, device_hint="")


# --- /health and /events ----------------------------------------------------


def make_service(factory=None):
    det = ws.WakeDetector(lambda f: 0.0)
    return ws.WakeService(det, stream_factory=factory, model_name="hey_jarvis_v0.1")


def fake_stream_factory(device="Microphone (Fake)"):
    def factory(callback):
        stream = SimpleNamespace(
            start=lambda: None, stop=lambda: None, close=lambda: None
        )
        return stream, device

    return factory


def no_mic_factory(callback):
    raise ws.NoMicError("no input device")


def busy_factory(callback):
    raise ws.MicBusyError("device in use")


def health(svc):
    return TestClient(ws.create_app(svc, run_audio=False)).get("/health").json()


def test_health_shape_with_open_mic():
    svc = make_service(fake_stream_factory())
    svc.open_mic()
    body = health(svc)
    assert set(body) == {
        "ok",
        "mic",
        "device",
        "model",
        "threshold",
        "cooldown_s",
        "wakes",
        "suppressed",
        "since",
    }
    assert body["ok"] is True
    assert body["mic"] == "open"
    assert body["device"] == "Microphone (Fake)"
    assert body["model"] == "hey_jarvis_v0.1"
    assert body["threshold"] == 0.5
    assert body["cooldown_s"] == 2.0
    assert body["wakes"] == 0 and body["suppressed"] == 0
    assert "T" in body["since"]


def test_missing_mic_gives_none_and_not_ok():
    svc = make_service(no_mic_factory)
    svc.open_mic()
    body = health(svc)
    assert body["mic"] == "none"
    assert body["ok"] is False


def test_busy_mic_gives_busy_and_not_ok():
    svc = make_service(busy_factory)
    svc.open_mic()
    body = health(svc)
    assert body["mic"] == "busy"
    assert body["ok"] is False


def test_health_counts_come_from_the_detector():
    svc = make_service(fake_stream_factory())
    svc.open_mic()
    svc.detector.wakes = 3
    svc.detector.suppressed = 1
    body = health(svc)
    assert (body["wakes"], body["suppressed"]) == (3, 1)


def test_websocket_refuses_foreign_origin_with_1008():
    client = TestClient(
        ws.create_app(make_service(fake_stream_factory()), run_audio=False)
    )
    with client.websocket_connect(
        "/events", headers={"origin": "https://evil.example"}
    ) as sock:
        with pytest.raises(WebSocketDisconnect) as exc:
            sock.receive_json()
    assert exc.value.code == 1008


def test_websocket_refuses_missing_origin_with_1008():
    client = TestClient(
        ws.create_app(make_service(fake_stream_factory()), run_audio=False)
    )
    with client.websocket_connect("/events") as sock:
        with pytest.raises(WebSocketDisconnect) as exc:
            sock.receive_json()
    assert exc.value.code == 1008


def test_trusted_origins_are_the_act_routes_set():
    assert ws.TRUSTED_ORIGINS is TRUSTED_ORIGINS


def test_websocket_ping_pong_and_speaking():
    svc = make_service(fake_stream_factory())
    client = TestClient(ws.create_app(svc, run_audio=False))
    with client.websocket_connect("/events", headers={"origin": GOOD_ORIGIN}) as sock:
        assert sock.receive_json() == {"type": "status", "mic": "none"}  # on connect
        sock.send_json({"type": "ping"})
        assert sock.receive_json() == {"type": "pong"}
        sock.send_json({"type": "speaking", "on": True})
        sock.send_json({"type": "ping"})
        assert sock.receive_json() == {"type": "pong"}  # speaking was handled first
        assert svc.detector.speaking is True
        sock.send_json({"type": "speaking", "on": False})
        sock.send_json({"type": "nonsense"})
        sock.send_json({"type": "ping"})
        assert sock.receive_json() == {"type": "pong"}
        assert svc.detector.speaking is False


def test_wake_is_broadcast_to_every_client():
    svc = make_service(fake_stream_factory())
    with TestClient(ws.create_app(svc, run_audio=False)) as client:
        ev = ws.WakeEvent(score=0.91, threshold=0.5, t_detect=1764673200123.4)
        with client.websocket_connect("/events", headers={"origin": GOOD_ORIGIN}) as a:
            with client.websocket_connect(
                "/events", headers={"origin": "http://localhost:5173"}
            ) as b:
                for sock in (a, b):
                    assert sock.receive_json()["type"] == "status"  # on connect
                client.portal.call(svc.broadcast, ev.message())
                for sock in (a, b):
                    assert sock.receive_json() == {
                        "type": "wake",
                        "score": 0.91,
                        "threshold": 0.5,
                        "t_detect": 1764673200123.4,
                    }


def test_import_has_no_side_effects():
    # Importing the module (done at the top of this file) must not open a mic,
    # load a model or start a server.
    assert not hasattr(ws, "_stream")
    assert not hasattr(ws, "_model")
    assert callable(ws.main)
