"""Time, timers, and reminders."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

from jarvis.tools.base import NO_ARGS, tool

log = logging.getLogger(__name__)


@tool(
    "get_time",
    "Get the current local date and time. Use for any 'what time/day is it' question.",
    NO_ARGS,
)
def get_time() -> str:
    return datetime.now().strftime("It is %A, %B %d, %Y, %I:%M %p.")


@tool(
    "set_timer",
    "Start a countdown timer that announces out loud when it finishes. "
    "Use for requests like 'set a timer for 5 minutes'.",
    {
        "type": "object",
        "properties": {
            "seconds": {
                "type": "integer",
                "description": "Total duration of the timer in seconds.",
            },
            "label": {
                "type": "string",
                "description": "Optional short label, e.g. 'pasta' or 'break'.",
            },
        },
        "required": ["seconds"],
    },
)
def set_timer(seconds: int, label: str = "", context=None) -> str:
    seconds = max(1, int(seconds))
    label = (label or "").strip()

    def _fire():
        what = f"Your {label} timer" if label else "Your timer"
        message = f"{what} is up, sir."
        if context is not None:
            context.speak(message)
        else:  # pragma: no cover - only when run outside the pipeline
            log.info("TIMER DONE: %s", message)

    timer = threading.Timer(seconds, _fire)
    timer.daemon = True
    timer.start()

    pretty = _humanize(seconds)
    return f"Timer set for {pretty}{f' ({label})' if label else ''}."


def _humanize(seconds: int) -> str:
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s and not h:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return " and ".join(parts) if parts else "0 seconds"
