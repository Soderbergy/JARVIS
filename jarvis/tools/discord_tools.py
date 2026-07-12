"""Discord voice-routing controls Jarvis can operate by voice.

Currently: *secret mode* — a toggle that keeps Jarvis silent in the Discord
voice call (speaking only on your local speakers) until you turn it back off.
"""

from __future__ import annotations

from jarvis.tools.base import tool

_SCHEMA = {
    "type": "object",
    "properties": {
        "on": {
            "type": "boolean",
            "description": "True to enable secret mode (silent in Discord), False to disable it.",
        }
    },
    "required": ["on"],
}


@tool(
    "discord_secret_mode",
    "Turn Discord secret mode on or off. When ON, Jarvis speaks only on the "
    "local speakers and stays silent in the Discord voice call, even if you're "
    "in it. When OFF, Jarvis speaks in the call again while you're connected. "
    "Use for phrases like 'go quiet in Discord', 'secret mode on/off', "
    "'stop talking in the call', 'you can talk in Discord again'.",
    _SCHEMA,
)
def discord_secret_mode(on: bool, context=None) -> str:
    if context is None or getattr(context, "routing", None) is None:
        return "Voice routing isn't available right now, sir."
    context.routing.secret_mode = bool(on)
    if on:
        return "Secret mode engaged, sir. I'll speak only to you and stay silent in the call."
    return "Secret mode off. I'll speak in the Discord call again when you're connected."
