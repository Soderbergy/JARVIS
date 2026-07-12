"""Speech-to-text using faster-whisper (local, offline, no API key).

Captures a single spoken command from the microphone with simple energy-based
endpointing (start on speech, stop after a trailing pause) and transcribes it.

Usage:
    stt = SpeechToText(cfg)
    text = stt.listen()      # records one command, returns transcribed text
"""

from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000          # what Whisper expects
_FRAME_MS = 30
_FRAME = SAMPLE_RATE * _FRAME_MS // 1000   # samples per read block
_DEFAULT_SILENCE_RMS = 450.0  # int16 RMS below this counts as silence
_START_TIMEOUT_S = 6.0        # give up if no speech starts within this window


class SpeechToText:
    def __init__(self, cfg):
        self._cfg = cfg
        self._model = None
        self._silence_seconds = float(cfg.stt.get("silence_seconds", 1.0))
        self._max_seconds = float(cfg.stt.get("max_record_seconds", 15))
        self._silence_rms = float(cfg.stt.get("silence_threshold", _DEFAULT_SILENCE_RMS))
        self._device_index = _resolve_device_index(cfg.audio.get("input_device"))

    # -- model ---------------------------------------------------------------
    def _load_model(self):
        if self._model is not None:
            return self._model
        from faster_whisper import WhisperModel

        size = str(self._cfg.stt.get("model_size", "base.en"))
        device = str(self._cfg.stt.get("device", "auto"))
        compute_pref = str(self._cfg.stt.get("compute_type", "auto"))

        # "auto" tries the GPU first, then CPU. We don't just build the model —
        # CUDA libs (cuBLAS/cuDNN) only fail at *encode* time, so we run a tiny
        # test transcription to prove the device works before committing to it.
        candidates = ["cuda", "cpu"] if device == "auto" else [device]
        last_error: Exception | None = None
        for dev in candidates:
            compute = compute_pref
            if compute == "auto":
                compute = "float16" if dev == "cuda" else "int8"
            try:
                log.info("Loading Whisper %r on %s (%s)...", size, dev, compute)
                model = WhisperModel(size, device=dev, compute_type=compute)
                # Force the encode path so missing CUDA DLLs surface here.
                list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), language="en")[0])
                self._model = model
                log.info("Speech-to-text ready on %s.", dev)
                return self._model
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if dev == "cuda":
                    log.warning("GPU speech-to-text unavailable (%s). Falling back to CPU.", exc)
                else:
                    log.error("Could not initialize speech-to-text on %s: %s", dev, exc)
        raise RuntimeError(f"Speech-to-text failed to initialize: {last_error}")

    def warmup(self) -> None:
        """Load the model ahead of time so the first command isn't slow."""
        self._load_model()

    # -- capture -------------------------------------------------------------
    def _record(self) -> np.ndarray:
        import sounddevice as sd

        silence_blocks_needed = int(self._silence_seconds * 1000 / _FRAME_MS)
        max_blocks = int(self._max_seconds * 1000 / _FRAME_MS)
        start_timeout_blocks = int(_START_TIMEOUT_S * 1000 / _FRAME_MS)

        collected: list[np.ndarray] = []
        started = False
        silent_run = 0

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=_FRAME,
            device=self._device_index,
        ) as stream:
            for i in range(max_blocks):
                block, _ = stream.read(_FRAME)
                block = block.reshape(-1)
                rms = float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))

                if not started:
                    if rms >= self._silence_rms:
                        started = True
                        collected.append(block.copy())
                    elif i >= start_timeout_blocks:
                        return np.empty(0, dtype=np.int16)  # nobody spoke
                    continue

                collected.append(block.copy())
                if rms < self._silence_rms:
                    silent_run += 1
                    if silent_run >= silence_blocks_needed:
                        break
                else:
                    silent_run = 0

        if not collected:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(collected)

    # -- public --------------------------------------------------------------
    def listen(self) -> str:
        """Record one command and return the transcribed text ("" if silent)."""
        audio_i16 = self._record()
        if audio_i16.size == 0:
            log.info("No speech captured.")
            return ""
        audio_f32 = audio_i16.astype(np.float32) / 32768.0
        model = self._load_model()
        segments, _ = model.transcribe(audio_f32, language="en", beam_size=1)
        text = " ".join(seg.text for seg in segments).strip()
        log.info("Transcribed: %r", text)
        return text


def _resolve_device_index(device):
    if device is None:
        return None
    try:
        return int(device)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from jarvis.config import Config

    cfg = Config.load()
    stt = SpeechToText(cfg)
    stt.warmup()
    print("Speak a command now...")
    print("Heard:", repr(stt.listen()))
