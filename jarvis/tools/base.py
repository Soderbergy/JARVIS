"""Convenience surface for defining tools.

Tool modules import ``tool`` from here and decorate their handler functions.
This just re-exports the global registry's decorator so tool modules don't need
to know about ``brain.registry`` internals.

A handler may optionally declare a ``context`` parameter to receive the running
pipeline context (config, audio sink, a ``speak()`` method, etc.).
"""

from __future__ import annotations

from jarvis.brain.registry import registry, tool

# Reusable empty schema for tools that take no arguments.
NO_ARGS: dict = {"type": "object", "properties": {}, "required": []}

__all__ = ["tool", "registry", "NO_ARGS"]
