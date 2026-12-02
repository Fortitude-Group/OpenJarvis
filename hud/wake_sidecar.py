"""Always-on "Hey Jarvis" wake-word sidecar for the JARVIS HUD.

Listens to the microphone with openWakeWord and tells the HUD, over a local
WebSocket, when it hears the wake phrase. Audio is processed in memory only:
it is never written to disk and never leaves the machine.

Run (from the OpenJarvis venv):
    python hud/wake_sidecar.py                 serve on 127.0.0.1:8732
    python hud/wake_sidecar.py --download      fetch the models, then exit
    python hud/wake_sidecar.py --list-devices  list WASAPI input devices, then exit

Settings (environment):
    JARVIS_WAKE_THRESHOLD   score needed to wake (default 0.5)
    JARVIS_WAKE_COOLDOWN_S  quiet period after a wake (default 2.0)
    JARVIS_WAKE_DEVICE      input device name substring (default: WASAPI default)

Contract: specs/001-jarvis-mission-control/contracts/wake-sidecar.md
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from openjarvis.server.act_routes import TRUSTED_ORIGINS

log = logging.getLogger("jarvis-wake")

HOST = "127.0.0.1"
PORT = 8732
SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280  # 80 ms at 16 kHz, what openWakeWord wants
SPEAKING_THRESHOLD = 0.85  # floor for the threshold while Jarvis is talking
SPEAKING_TTL_S = 30.0  # a stuck "speaking" flag clears after this long
MIC_WATCHDOG_S = 5.0  # no frames for this long means the stream has died
MIC_RETRY_S = 5.0

MODEL_FILE = "hey_jarvis_v0.1.onnx"
MODEL_NAME = "hey_jarvis_v0.1"
REQUIRED_MODEL_FILES = (
    MODEL_FILE,
    "melspectrogram.onnx",
    "embedding_model.onnx",
    "silero_vad.onnx",
)


class NoMicError(RuntimeError):
    """No usable input device."""


class MicBusyError(RuntimeError):
    """An input device exists but could not be opened."""


# --- pure detection core (no audio, no network) -----------------------------


@dataclass
class WakeEvent:
    score: float
    threshold: float
    t_detect: float  # epoch milliseconds

    def message(self) -> dict:
        return {
            "type": "wake",
            "score": self.score,
            "threshold": self.threshold,
            "t_detect": self.t_detect,
        }


class WakeDetector:
    """Turns a stream of model scores into wake events.

    `score_fn(frame) -> float` is the model; `clock` is monotonic seconds. Both
    are injected so this class is testable with no audio and no real time.
    """

    def __init__(
        self,
        score_fn: Callable[[np.ndarray], float],
        threshold: float = 0.5,
        cooldown_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._score_fn = score_fn
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._speaking_until: Optional[float] = None
        self._last_wake: Optional[float] = None
        self.wakes = 0
        self.suppressed = 0

    # speaking flag ---------------------------------------------------------

    def set_speaking(self, on: bool) -> None:
        with self._lock:
            self._speaking_until = self._clock() + SPEAKING_TTL_S if on else None

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._speaking_locked()

    def _speaking_locked(self) -> bool:
        if self._speaking_until is None:
            return False
        if self._clock() >= self._speaking_until:
            self._speaking_until = None
            log.info(
                "speaking flag timed out after %.0fs; threshold back to normal",
                SPEAKING_TTL_S,
            )
            return False
        return True

    def effective_threshold(self) -> float:
        with self._lock:
            return self._effective_locked()

    def _effective_locked(self) -> float:
        if self._speaking_locked():
            return max(self.threshold, SPEAKING_THRESHOLD)
        return self.threshold

    # detection -------------------------------------------------------------

    def process(self, frame: np.ndarray) -> Optional[WakeEvent]:
        if frame.dtype != np.int16 or frame.shape != (FRAME_SAMPLES,):
            raise ValueError(
                f"expected {FRAME_SAMPLES} int16 samples, "
                f"got {frame.shape} {frame.dtype}"
            )
        score = float(self._score_fn(frame))
        with self._lock:
            effective = self._effective_locked()
            if score < self.threshold:
                return None
            if score < effective:
                self.suppressed += 1
                log.info(
                    "suppressed detection score=%.2f (needs %.2f while speaking)",
                    score,
                    effective,
                )
                return None
            now = self._clock()
            if self._last_wake is not None and now - self._last_wake < self.cooldown_s:
                log.debug("detection score=%.2f inside cooldown, ignored", score)
                return None
            self._last_wake = now
            self.wakes += 1
            log.info("wake score=%.2f threshold=%.2f", score, effective)
            return WakeEvent(
                score=round(score, 4),
                threshold=effective,
                t_detect=round(self._wall_clock() * 1000.0, 1),
            )


# --- audio input ------------------------------------------------------------


def _wasapi_input_devices(sd: Any) -> list[tuple[int, str]]:
    """(index, name) of every input device on the WASAPI host API."""
    for api in sd.query_hostapis():
        if "WASAPI" in api["name"].upper():
            out = []
            for idx in api["devices"]:
                dev = sd.query_devices(idx)
                if dev["max_input_channels"] > 0:
                    out.append((idx, dev["name"]))
            return out
    return []


def find_input_device(sd: Any, hint: str = "") -> tuple[int, str]:
    """Pick a WASAPI input device by name substring, else the WASAPI default.

    sounddevice's own default is MME on this machine, so the WASAPI device has
    to be chosen explicitly (research R11).
    """
    devices = _wasapi_input_devices(sd)
    if not devices:
        raise NoMicError("no WASAPI input devices")
    if hint:
        for idx, name in devices:
            if hint.lower() in name.lower():
                return idx, name
        raise NoMicError(f"no WASAPI input device matches {hint!r}")
    for api in sd.query_hostapis():
        if "WASAPI" in api["name"].upper():
            default = api.get("default_input_device", -1)
            for idx, name in devices:
                if idx == default:
                    return idx, name
    raise NoMicError("WASAPI has no default input device")


def open_stream(sd: Any, callback: Callable, device_hint: str = "") -> tuple[Any, str]:
    """Open and start a shared-mode 16 kHz mono int16 input stream."""
    idx, name = find_input_device(sd, device_hint)
    try:
        stream = sd.InputStream(
            device=idx,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SAMPLES,
            callback=callback,
            extra_settings=sd.WasapiSettings(exclusive=False, auto_convert=True),
        )
        stream.start()
    except Exception as exc:  # PortAudioError and friends
        raise MicBusyError(f"could not open {name!r}: {exc}") from exc
    return stream, name


# --- the service ------------------------------------------------------------


class WakeService:
    """Owns the mic stream, the detector and the connected HUD sockets."""

    def __init__(
        self,
        detector: WakeDetector,
        stream_factory: Optional[Callable[[Callable], tuple[Any, str]]] = None,
        model_name: str = MODEL_NAME,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.detector = detector
        self.model_name = model_name
        self._stream_factory = stream_factory
        self._clock = clock
        self._stream: Any = None
        self.mic = "none"
        self.device = ""
        self.since = datetime.now().isoformat(timespec="seconds")
        self._clients: set[WebSocket] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queue: Optional[asyncio.Queue] = None
        self._tasks: list[asyncio.Task] = []
        self._last_frame = self._clock()
        self._dropped = 0
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="wake-predict"
        )

    # mic -------------------------------------------------------------------

    def open_mic(self) -> str:
        """Try to open the mic; returns the new state ("open", "busy", "none")."""
        self.close_mic()
        if self._stream_factory is None:
            raise RuntimeError("no stream factory configured")
        try:
            self._stream, self.device = self._stream_factory(self._on_audio)
            state = "open"
            self._last_frame = self._clock()
        except NoMicError as exc:
            log.warning("no microphone: %s", exc)
            state = "none"
        except MicBusyError as exc:
            log.warning("microphone busy: %s", exc)
            state = "busy"
        self.mic = state
        return state

    def close_mic(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
            with contextlib.suppress(Exception):
                stream.close()

    def _on_audio(self, indata, frames, time_info, status) -> None:
        """Runs on the PortAudio thread: hand the frame to the event loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        frame = np.array(indata[:, 0], dtype=np.int16, copy=True)
        self._last_frame = self._clock()
        loop.call_soon_threadsafe(self._enqueue, frame)

    def _enqueue(self, frame: np.ndarray) -> None:
        if self._queue is None:
            return
        try:
            self._queue.put_nowait(frame)
        except asyncio.QueueFull:
            self._dropped += 1
            if self._dropped % 50 == 1:
                log.warning(
                    "detector is behind; dropped %d frames so far", self._dropped
                )

    # sockets ---------------------------------------------------------------

    async def broadcast(self, message: dict) -> None:
        for sock in list(self._clients):
            try:
                await sock.send_json(message)
            except Exception:
                self._clients.discard(sock)

    def add_client(self, sock: WebSocket) -> None:
        self._clients.add(sock)

    def remove_client(self, sock: WebSocket) -> None:
        self._clients.discard(sock)

    # background work -------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=100)
        self._tasks = [
            asyncio.create_task(self._consume()),
            asyncio.create_task(self._supervise()),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._tasks = []
        self.close_mic()
        self._executor.shutdown(wait=False, cancel_futures=True)

    async def _consume(self) -> None:
        assert self._queue is not None and self._loop is not None
        while True:
            frame = await self._queue.get()
            try:
                event = await self._loop.run_in_executor(
                    self._executor, self.detector.process, frame
                )
            except Exception:
                log.exception("detector failed on a frame")
                continue
            if event is not None:
                await self.broadcast(event.message())

    async def _supervise(self) -> None:
        """Open the mic, and re-open it if it is missing, busy or has died."""
        assert self._loop is not None
        while True:
            previous = self.mic
            if self.mic == "open" and self._clock() - self._last_frame > MIC_WATCHDOG_S:
                log.warning(
                    "no audio for %.0fs; reopening the microphone", MIC_WATCHDOG_S
                )
                self.mic = "none"
                self.close_mic()
            if self.mic != "open":
                # Opened on the loop thread on purpose: PortAudio WASAPI fails with
                # "Unanticipated host error" when the stream is opened from a worker
                # thread (checked on this PC). It blocks for a few hundred ms at most.
                self.open_mic()
            if self.mic != previous:
                log.info("microphone: %s (%s)", self.mic, self.device or "-")
                await self.broadcast({"type": "status", "mic": self.mic})
            await asyncio.sleep(MIC_RETRY_S if self.mic != "open" else 1.0)

    # health ----------------------------------------------------------------

    def health(self) -> dict:
        return {
            "ok": self.mic == "open",
            "mic": self.mic,
            "device": self.device,
            "model": self.model_name,
            "threshold": self.detector.threshold,
            "cooldown_s": self.detector.cooldown_s,
            "wakes": self.detector.wakes,
            "suppressed": self.detector.suppressed,
            "since": self.since,
        }


# --- HTTP / WebSocket app ---------------------------------------------------


def create_app(service: WakeService, run_audio: bool = True) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        if run_audio:
            await service.start()
        try:
            yield
        finally:
            if run_audio:
                await service.stop()

    app = FastAPI(title="JARVIS wake sidecar", lifespan=lifespan)
    app.state.service = service

    @app.get("/health")
    def health() -> dict:
        return service.health()

    @app.websocket("/events")
    async def events(sock: WebSocket) -> None:
        await sock.accept()
        if sock.headers.get("origin") not in TRUSTED_ORIGINS:
            log.warning("refused /events from origin %r", sock.headers.get("origin"))
            await sock.close(code=1008)
            return
        service.add_client(sock)
        try:
            await sock.send_json({"type": "status", "mic": service.mic})
            while True:
                try:
                    msg = json.loads(await sock.receive_text())
                except json.JSONDecodeError:
                    continue
                kind = msg.get("type") if isinstance(msg, dict) else None
                if kind == "ping":
                    await sock.send_json({"type": "pong"})
                elif kind == "speaking":
                    service.detector.set_speaking(bool(msg.get("on")))
        except WebSocketDisconnect:
            pass
        finally:
            service.remove_client(sock)

    return app


# --- models and command line ------------------------------------------------


def models_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "jarvis-hud" / "models"


def models_present(directory: Path) -> bool:
    return all((directory / name).is_file() for name in REQUIRED_MODEL_FILES)


def download_models(directory: Path) -> None:
    from openwakeword.utils import download_models as fetch

    directory.mkdir(parents=True, exist_ok=True)
    log.info("downloading wake word models to %s", directory)
    fetch(model_names=["hey_jarvis"], target_directory=str(directory))
    missing = [n for n in REQUIRED_MODEL_FILES if not (directory / n).is_file()]
    if missing:
        raise RuntimeError(f"download finished but these files are missing: {missing}")


def load_score_fn(directory: Path) -> Callable[[np.ndarray], float]:
    """Load hey_jarvis from `directory` (ONNX; tflite does not work on Windows).

    openWakeWord's Model builds its VAD from the package's own resources folder
    and ignores `directory`, so the VAD is built here from the downloaded copy
    and attached afterwards.
    """
    from openwakeword.model import Model
    from openwakeword.vad import VAD

    model = Model(
        wakeword_models=[str(directory / MODEL_FILE)],
        inference_framework="onnx",
        vad_threshold=0,
        melspec_model_path=str(directory / "melspectrogram.onnx"),
        embedding_model_path=str(directory / "embedding_model.onnx"),
    )
    model.vad = VAD(model_path=str(directory / "silero_vad.onnx"))
    model.vad_threshold = 0.5

    def score(frame: np.ndarray) -> float:
        return float(model.predict(frame).get(MODEL_NAME, 0.0))

    return score


def list_devices() -> None:
    import sounddevice as sd

    devices = _wasapi_input_devices(sd)
    if not devices:
        print("No WASAPI input devices found.")
        return
    default = None
    with contextlib.suppress(NoMicError):
        default = find_input_device(sd, "")[0]
    for idx, name in devices:
        print(f"{idx:>3}  {name}{'   (default)' if idx == default else ''}")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError:
        log.warning("ignoring %s=%r, not a number", name, raw)
        return default


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="JARVIS wake-word sidecar")
    parser.add_argument(
        "--download", action="store_true", help="fetch the models and exit"
    )
    parser.add_argument(
        "--list-devices", action="store_true", help="list WASAPI inputs and exit"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    directory = models_dir()
    if args.list_devices:
        list_devices()
        return 0
    if args.download:
        download_models(directory)
        print(f"Models ready in {directory}")
        return 0

    if not models_present(directory):
        download_models(directory)

    threshold = _env_float("JARVIS_WAKE_THRESHOLD", 0.5)
    cooldown = _env_float("JARVIS_WAKE_COOLDOWN_S", 2.0)
    hint = os.environ.get("JARVIS_WAKE_DEVICE", "")

    import sounddevice as sd

    detector = WakeDetector(
        load_score_fn(directory), threshold=threshold, cooldown_s=cooldown
    )
    service = WakeService(
        detector,
        stream_factory=lambda cb: open_stream(sd, cb, hint),
        model_name=MODEL_NAME,
    )
    app = create_app(service)

    import uvicorn

    log.info(
        "wake sidecar on http://%s:%d (threshold %.2f, cooldown %.1fs)",
        HOST,
        PORT,
        threshold,
        cooldown,
    )
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
