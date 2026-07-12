"""Text-to-speech using ElevenLabs, streamed as raw PCM into an AudioSink.

We request ``pcm_24000`` output (24 kHz, 16-bit, mono) rather than MP3 so the
audio can be played locally and forwarded to Discord without any decoding step.
The stream starts arriving almost immediately, so playback begins fast.

Usage:
    tts = TextToSpeech(cfg)
    tts.speak("Hello sir.", sink)
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

# Requested output format -> (elevenlabs format string, sample rate).
_OUTPUT_FORMAT = "pcm_24000"
_SAMPLE_RATE = 24_000
# A pleasant British-male default ("Daniel") for the Jarvis vibe, used when no
# voice_id is configured. Override in config.yaml -> tts.voice_id.
_DEFAULT_VOICE_ID = "onwK4e9ZLuTAKqWW03F9"


class TextToSpeech:
    def __init__(self, cfg):
        self._cfg = cfg
        self._client = None
        self._voice_id = str(cfg.tts.get("voice_id", "")) or _DEFAULT_VOICE_ID
        self._model_id = str(cfg.tts.get("model_id", "eleven_turbo_v2_5"))

    def _get_client(self):
        if self._client is None:
            from elevenlabs.client import ElevenLabs

            self._cfg.secrets.require("elevenlabs_api_key")
            self._client = ElevenLabs(api_key=self._cfg.secrets.elevenlabs_api_key)
        return self._client

    def stream(self, text: str):
        """Yield raw PCM byte chunks for ``text``."""
        client = self._get_client()
        return client.text_to_speech.convert(
            voice_id=self._voice_id,
            model_id=self._model_id,
            output_format=_OUTPUT_FORMAT,
            text=text,
        )

    def speak(self, text: str, sink) -> None:
        """Synthesize ``text`` and play it through ``sink`` (blocks until done)."""
        text = (text or "").strip()
        if not text:
            return
        log.info("Speaking: %r", text)
        try:
            sink.play(self.stream(text), sample_rate=_SAMPLE_RATE, channels=1)
        except Exception:
            log.exception("TTS playback failed.")


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO)
    from jarvis.audio.sink import default_sink
    from jarvis.config import Config

    cfg = Config.load()
    phrase = " ".join(sys.argv[1:]) or "Systems online. All functions nominal, sir."
    TextToSpeech(cfg).speak(phrase, default_sink(cfg))
