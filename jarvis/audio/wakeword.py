"""Wake-word detection with a pluggable engine.

Two engines, selected by ``wakeword.engine`` in config:

  * "openwakeword" (default) — fully open-source, offline, **no account**.
    Uses the pretrained "Hey Jarvis" model, so the wake phrase is "Hey Jarvis".
    Runs on onnxruntime; models download automatically on first run.

  * "porcupine" — Picovoice Porcupine's built-in "Jarvis" keyword. Very
    accurate, but needs a (free-tier) Picovoice AccessKey in .env.

Both present the same interface:

    with WakeWordListener(cfg) as listener:
        listener.wait()      # blocks until the wake word is heard
"""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
_OWW_FRAME = 1280  # 80 ms at 16 kHz — openWakeWord's expected chunk


class WakeWordListener:
    """Facade that delegates to the configured engine."""

    def __init__(self, cfg):
        engine = str(cfg.wakeword.get("engine", "openwakeword")).lower()
        if engine == "porcupine":
            self._engine: _Engine = _PorcupineEngine(cfg)
        else:
            self._engine = _OpenWakeWordEngine(cfg)

    def __enter__(self) -> "WakeWordListener":
        self._engine.start()
        return self

    def __exit__(self, *exc) -> None:
        self._engine.stop()

    def start(self) -> None:
        self._engine.start()

    def stop(self) -> None:
        self._engine.stop()

    def wait(self) -> None:
        self._engine.wait()


class _Engine:
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def wait(self) -> None: ...


class _OpenWakeWordEngine(_Engine):
    def __init__(self, cfg):
        self._cfg = cfg
        self._model_name = str(cfg.wakeword.get("model", "hey_jarvis"))
        self._threshold = float(cfg.wakeword.get("threshold", 0.5))
        self._device = _resolve_device_index(cfg.audio.get("input_device"))
        self._model = None
        self._stream = None
        self._armed = True  # rising-edge trigger, so we don't double-fire

    def start(self) -> None:
        import sounddevice as sd
        from openwakeword.model import Model
        from openwakeword.utils import download_models

        download_models([self._model_name])  # no-op if already present
        self._model = Model(wakeword_models=[self._model_name], inference_framework="onnx")
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=_OWW_FRAME,
            device=self._device,
        )
        self._stream.start()
        log.info("Wake-word listener started (openWakeWord, phrase 'Hey %s').", self._model_name.split("_")[-1].title())

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        self._model = None

    def wait(self) -> None:
        if self._stream is None or self._model is None:
            raise RuntimeError("WakeWordListener not started — use as a context manager.")
        while True:
            block, _ = self._stream.read(_OWW_FRAME)
            scores = self._model.predict(block.reshape(-1))
            score = scores.get(self._model_name, 0.0)
            if score < self._threshold:
                self._armed = True  # dropped below — ready to trigger again
            elif self._armed:
                self._armed = False
                log.info("Wake word detected (score %.2f).", score)
                _reset(self._model)
                return


class _PorcupineEngine(_Engine):
    def __init__(self, cfg):
        self._cfg = cfg
        self._keyword = str(cfg.wakeword.get("keyword", "jarvis"))
        self._sensitivity = float(cfg.wakeword.get("sensitivity", 0.5))
        self._porcupine = None
        self._recorder = None

    def start(self) -> None:
        import pvporcupine
        from pvrecorder import PvRecorder

        self._cfg.secrets.require("picovoice_access_key")
        self._porcupine = pvporcupine.create(
            access_key=self._cfg.secrets.picovoice_access_key,
            keywords=[self._keyword],
            sensitivities=[self._sensitivity],
        )
        self._recorder = PvRecorder(
            frame_length=self._porcupine.frame_length,
            device_index=_resolve_device_index(self._cfg.audio.get("input_device"), default=-1),
        )
        self._recorder.start()
        log.info("Wake-word listener started (Porcupine, keyword %r).", self._keyword)

    def stop(self) -> None:
        if self._recorder is not None:
            try:
                self._recorder.stop()
            finally:
                self._recorder.delete()
                self._recorder = None
        if self._porcupine is not None:
            self._porcupine.delete()
            self._porcupine = None

    def wait(self) -> None:
        if self._recorder is None or self._porcupine is None:
            raise RuntimeError("WakeWordListener not started — use as a context manager.")
        while True:
            frame = self._recorder.read()
            if self._porcupine.process(frame) >= 0:
                log.info("Wake word detected.")
                return


def _reset(model) -> None:
    """Clear openWakeWord's internal buffers after a detection, if supported."""
    try:
        model.reset()
    except Exception:  # noqa: BLE001 - older versions expose buffers differently
        try:
            for buf in model.prediction_buffer.values():
                buf.clear()
        except Exception:  # noqa: BLE001
            pass


def _resolve_device_index(device, default=None):
    if device is None:
        return default
    try:
        return int(device)
    except (TypeError, ValueError):
        return default


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from jarvis.config import Config

    cfg = Config.load()
    print("Listening for the wake word... (Ctrl+C to quit)")
    try:
        with WakeWordListener(cfg) as wl:
            while True:
                wl.wait()
                print("  -> Detected!")
    except KeyboardInterrupt:
        print("\nStopped.")
