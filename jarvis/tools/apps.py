"""Open applications, files, and folders on Windows."""

from __future__ import annotations

import logging
import os
import subprocess

from jarvis.tools.base import tool

log = logging.getLogger(__name__)

# Friendly name -> what to actually launch. Extend freely.
_APP_ALIASES = {
    "notepad": "notepad",
    "calculator": "calc",
    "calc": "calc",
    "paint": "mspaint",
    "explorer": "explorer",
    "file explorer": "explorer",
    "task manager": "taskmgr",
    "cmd": "cmd",
    "command prompt": "cmd",
    "terminal": "wt",
    "powershell": "powershell",
    "settings": "ms-settings:",
    "spotify": "spotify:",
    "chrome": "chrome",
    "edge": "msedge",
    "browser": "msedge",
    "steam": "steam:",
    "discord": "discord",
}


@tool(
    "open_application",
    "Launch an application by name, e.g. 'Spotify', 'Notepad', 'Chrome', "
    "'Task Manager'. Use for any 'open/launch/start <app>' request.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "The application to open."}
        },
        "required": ["name"],
    },
)
def open_application(name: str) -> str:
    raw = (name or "").strip()
    if not raw:
        return "No application name was given."
    target = _APP_ALIASES.get(raw.lower(), raw)

    # A protocol/URI (spotify:, ms-settings:) or registered app opens cleanly
    # via the shell's "start"; a bare exe name resolves off PATH the same way.
    try:
        subprocess.Popen(["cmd", "/c", "start", "", target], shell=False)
        return f"Opening {raw}."
    except Exception as exc:  # noqa: BLE001
        log.exception("Failed to open application %r", target)
        return f"I couldn't open {raw}: {exc}"


@tool(
    "open_path",
    "Open a file or folder by its full path in the default program / Explorer. "
    "Use when the user names a specific file or directory to open.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Absolute path to a file or folder."}
        },
        "required": ["path"],
    },
)
def open_path(path: str) -> str:
    p = os.path.expandvars(os.path.expanduser((path or "").strip()))
    if not p:
        return "No path was given."
    if not os.path.exists(p):
        return f"That path doesn't exist: {p}"
    try:
        os.startfile(p)  # type: ignore[attr-defined]  # Windows-only
        return f"Opening {p}."
    except Exception as exc:  # noqa: BLE001
        log.exception("Failed to open path %r", p)
        return f"I couldn't open that: {exc}"
