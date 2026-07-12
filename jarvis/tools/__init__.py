"""Tool modules. Importing a module runs its ``@tool`` decorators, which
register the tools into the global registry.

Heavy or platform-specific dependencies are imported lazily *inside* each
handler, so importing a tool module here is cheap and safe even if, say, the
Destiny or Windows-audio libraries aren't installed yet.
"""

from __future__ import annotations

import importlib
import logging

log = logging.getLogger(__name__)

# Tool modules to load. Each self-registers on import.
_MODULES = [
    "jarvis.tools.productivity",
    "jarvis.tools.apps",
    "jarvis.tools.system",
    "jarvis.tools.web",
    "jarvis.tools.discord_tools",
    "jarvis.tools.destiny.tools",
]


def load_all_tools() -> None:
    """Import every tool module so its tools register themselves."""
    for name in _MODULES:
        try:
            importlib.import_module(name)
        except Exception:  # noqa: BLE001 - one bad module shouldn't kill the rest
            log.exception("Failed to load tool module %s", name)
