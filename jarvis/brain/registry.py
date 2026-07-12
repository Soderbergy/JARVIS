"""The Tool Registry — the heart of Jarvis's extensibility.

Every capability (open an app, set the volume, transfer a Destiny item, ...) is
a small function decorated with ``@tool``. The decorator captures a name,
description, and JSON input schema, and registers the function in a global
registry. The Claude brain hands Claude the list of schemas and dispatches
whatever Claude decides to call.

Adding a new ability later is just: write a function, decorate it, make sure its
module is imported. No changes to the core loop.

    from jarvis.brain.registry import tool

    @tool(
        "get_time",
        "Return the current local date and time.",
        {"type": "object", "properties": {}, "required": []},
    )
    def get_time() -> str:
        from datetime import datetime
        return datetime.now().strftime("%A, %B %d, %Y at %I:%M %p")
"""

from __future__ import annotations

import inspect
import logging
from dataclasses import dataclass
from typing import Any, Callable

log = logging.getLogger(__name__)

ToolFn = Callable[..., Any]


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: ToolFn

    def schema(self) -> dict:
        """The Anthropic tool definition."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, tool_obj: Tool) -> None:
        if tool_obj.name in self._tools:
            log.warning("Tool %r registered more than once — overwriting.", tool_obj.name)
        self._tools[tool_obj.name] = tool_obj

    def tool(self, name: str, description: str, input_schema: dict) -> Callable[[ToolFn], ToolFn]:
        """Decorator: register the wrapped function as a tool."""

        def decorator(fn: ToolFn) -> ToolFn:
            self.add(Tool(name=name, description=description, input_schema=input_schema, handler=fn))
            return fn

        return decorator

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self._tools.values()]

    def names(self) -> list[str]:
        return list(self._tools)

    def dispatch(self, name: str, tool_input: dict, *, context: Any = None) -> tuple[str, bool]:
        """Run a tool by name. Returns (result_text, is_error).

        Handlers may optionally accept a ``context`` keyword (the pipeline
        context object, useful for tools that need config or the audio sink);
        it's passed only if the handler declares it.
        """
        tool_obj = self._tools.get(name)
        if tool_obj is None:
            return f"Error: unknown tool {name!r}.", True

        kwargs = dict(tool_input or {})
        if _accepts_kwarg(tool_obj.handler, "context"):
            kwargs["context"] = context
        try:
            result = tool_obj.handler(**kwargs)
            return ("" if result is None else str(result)), False
        except Exception as exc:  # noqa: BLE001 - report back to Claude, don't crash
            log.exception("Tool %r failed.", name)
            return f"Error running {name}: {exc}", True


def _accepts_kwarg(fn: ToolFn, name: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):  # pragma: no cover
        return False
    params = sig.parameters
    if name in params:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


# The global registry that all tool modules register into, plus a module-level
# ``tool`` decorator bound to it for convenient imports.
registry = ToolRegistry()
tool = registry.tool
