"""Shared runtime state for audio routing.

A single :class:`Routing` object is created by the pipeline and handed to the
audio sink, the Discord bot, and tools. It decides, per spoken utterance, where
Jarvis's voice should go so you never hear him twice:

  * **You're in the Discord voice call** (detected by your Discord user id) and
    secret mode is off  -> route to Discord only (your headset already hears the
    call, so the local speakers stay quiet).
  * **Otherwise** -> route to the local speakers.

Secret mode is a manual override (a voice command) that keeps Jarvis off the
Discord call entirely until you turn it back on — handy when you want a private
reply while still connected.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Routing:
    secret_mode: bool = False   # when True, never speak into the Discord call
    user_in_voice: bool = False  # set by the Discord bot from voice-state updates

    def discord_active(self) -> bool:
        """True when Jarvis's voice should go to the Discord call this utterance."""
        return self.user_in_voice and not self.secret_mode

    def speakers_active(self) -> bool:
        """Local speakers play whenever Discord isn't the exclusive target."""
        return not self.discord_active()
