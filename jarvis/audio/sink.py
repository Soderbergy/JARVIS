"""Audio output fan-out.

TTS never writes straight to the speakers. It writes to an :class:`AudioSink`
that duplicates the raw PCM stream to any number of :class:`AudioOutput`
targets — local speakers always, and (later) the Discord voice channel when the
bot is connected. Adding another destination is just another output.

All audio flowing through here is raw signed 16-bit little-endian PCM. Each
output is told the sample rate / channel count via ``begin()`` before any
``write()`` calls.
"""

from __future__ import annotations

import logging
from typing import Iterable, Protocol

log = logging.getLogger(__name__)


class AudioOutput(Protocol):
    """A destination for raw PCM audio.

    An output may optionally expose ``active() -> bool``; when it returns False
    the sink skips it for that utterance (used to route to Discord *or* the local
    speakers, never both — see :mod:`jarvis.state`).
    """

    def begin(self, sample_rate: int, channels: int) -> None: ...
    def write(self, pcm: bytes) -> None: ...
    def end(self) -> None: ...


class SpeakerOutput:
    """Plays PCM on the local default (or configured) output device."""

    def __init__(self, device=None, gate=None):
        self._device = device
        self._gate = gate  # optional callable -> bool; None means always on
        self._stream = None

    def active(self) -> bool:
        return self._gate() if self._gate is not None else True

    def begin(self, sample_rate: int, channels: int) -> None:
        import sounddevice as sd

        self._stream = sd.RawOutputStream(
            samplerate=sample_rate,
            channels=channels,
            dtype="int16",
            device=self._device,
        )
        self._stream.start()

    def write(self, pcm: bytes) -> None:
        if self._stream is not None and pcm:
            self._stream.write(pcm)

    def end(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class AudioSink:
    """Fans one PCM stream out to every registered output."""

    def __init__(self, outputs: list[AudioOutput] | None = None):
        self._outputs: list[AudioOutput] = list(outputs or [])

    def add(self, output: AudioOutput) -> None:
        self._outputs.append(output)

    def remove(self, output: AudioOutput) -> None:
        if output in self._outputs:
            self._outputs.remove(output)

    def play(self, chunks: Iterable[bytes], sample_rate: int, channels: int = 1) -> None:
        """Stream ``chunks`` of PCM to the currently-active outputs, begin→write→end."""
        outputs = [out for out in self._outputs if _output_active(out)]
        for out in outputs:
            _safe(out.begin, sample_rate, channels)
        try:
            for chunk in chunks:
                for out in outputs:
                    _safe(out.write, chunk)
        finally:
            for out in outputs:
                _safe(out.end)


def _safe(fn, *args) -> None:
    """Never let one broken output (e.g. Discord dropped) kill playback."""
    try:
        fn(*args)
    except Exception:  # noqa: BLE001 - isolation is the whole point
        log.exception("Audio output error in %s", getattr(fn, "__qualname__", fn))


def _output_active(out) -> bool:
    """An output is live unless it declares ``active()`` returning False."""
    check = getattr(out, "active", None)
    if check is None:
        return True
    try:
        return bool(check())
    except Exception:  # noqa: BLE001 - a broken gate shouldn't silence Jarvis
        log.exception("Output gate error; keeping %s active", out)
        return True


def default_sink(cfg, routing=None) -> AudioSink:
    """A sink wired to the local speakers per config.

    When a :class:`jarvis.state.Routing` is given, the speakers are gated so they
    fall silent while Jarvis is routed exclusively to the Discord voice call.
    """
    gate = routing.speakers_active if routing is not None else None
    return AudioSink([SpeakerOutput(device=cfg.audio.get("output_device"), gate=gate)])
