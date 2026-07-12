"""The pipeline: wake word -> speech-to-text -> Claude (+tools) -> speech.

``Context`` is the shared object handed to tools so they can talk back to the
user (``speak``), reach config, or attach outputs. ``Pipeline`` runs the
continuous listen/think/respond loop.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from jarvis.audio.sink import AudioSink, default_sink
from jarvis.audio.stt import SpeechToText
from jarvis.audio.tts import TextToSpeech
from jarvis.audio.wakeword import WakeWordListener
from jarvis.brain.claude_brain import ClaudeBrain
from jarvis.brain.registry import registry
from jarvis.state import Routing
from jarvis.tools import load_all_tools

log = logging.getLogger(__name__)


@dataclass
class Context:
    """Shared runtime handed to tools and the brain."""

    cfg: Any
    sink: AudioSink
    tts: TextToSpeech
    routing: Routing = field(default_factory=Routing)  # where Jarvis's voice goes
    extras: dict = field(default_factory=dict)  # place for e.g. the Discord bot

    def speak(self, text: str) -> None:
        """Say something out loud (local speakers + any attached outputs)."""
        self.tts.speak(text, self.sink)


class Pipeline:
    def __init__(self, cfg):
        self.cfg = cfg
        self.tts = TextToSpeech(cfg)
        self.routing = Routing()
        self.sink = default_sink(cfg, routing=self.routing)
        self.stt = SpeechToText(cfg)
        self.context = Context(cfg=cfg, sink=self.sink, tts=self.tts, routing=self.routing)
        load_all_tools()
        log.info("Loaded tools: %s", ", ".join(registry.names()) or "(none)")
        self.brain = ClaudeBrain(cfg, registry, context=self.context)

    def handle_command(self, text: str) -> None:
        """Run one transcribed command through the brain and speak the reply."""
        reply = self.brain.chat(text)
        if reply:
            self.context.speak(reply)

    def run(self) -> None:
        """The main loop. Blocks forever (Ctrl+C to stop)."""
        log.info("Warming up speech-to-text...")
        self.stt.warmup()

        ack = str(self.cfg.tts.get("ack_on_wake", "") or "")
        print('JARVIS is online. Say "Hey Jarvis" to wake me. (Ctrl+C to quit)')

        with WakeWordListener(self.cfg) as wake:
            while True:
                wake.wait()
                if ack:
                    self.context.speak(ack)
                command = self.stt.listen()
                if not command:
                    log.info("No command heard after wake word.")
                    continue
                print(f"  you: {command}")
                try:
                    self.handle_command(command)
                except Exception:  # noqa: BLE001 - never let one command kill Jarvis
                    log.exception("Error handling command.")
                    self.context.speak("Sorry sir, something went wrong.")
