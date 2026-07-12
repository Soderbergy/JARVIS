"""The Claude brain: turns a spoken command into a spoken reply, calling tools.

Runs a manual agentic tool-use loop (per the Anthropic SDK docs): send the
conversation plus the tool schemas, and while Claude asks for tools, run them
and feed the results back, until Claude produces a final text answer.

Design choices for a *voice* assistant:
  * Thinking is disabled by default — it adds latency, and spoken commands
    rarely need deep reasoning. Flip ``brain.thinking`` in config to re-enable.
  * No ``temperature`` / ``top_p`` — Sonnet 5 (the default model) rejects
    non-default sampling params, and personality comes from the system prompt.
  * ``max_tokens`` is small — replies are one or two sentences, spoken aloud.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

_MAX_TOOL_ROUNDS = 6  # safety cap on tool round-trips per command


class ClaudeBrain:
    def __init__(self, cfg, registry, *, context: Any = None):
        self._cfg = cfg
        self._registry = registry
        self._context = context
        self._client = None
        self._model = str(cfg.brain.get("model", "claude-sonnet-5"))
        self._max_tokens = int(cfg.brain.get("max_tokens", 1024))
        self._system = str(cfg.brain.get("system_prompt", "You are JARVIS."))
        self._thinking = str(cfg.brain.get("thinking", "disabled"))
        self._messages: list[dict] = []  # conversation memory within a session

    def _get_client(self):
        if self._client is None:
            import anthropic

            self._cfg.secrets.require("anthropic_api_key")
            self._client = anthropic.Anthropic(api_key=self._cfg.secrets.anthropic_api_key)
        return self._client

    def reset(self) -> None:
        """Forget the conversation (e.g. on a long pause)."""
        self._messages.clear()

    def _create(self, client, tools):
        # Cache the stable prefix (tools + system prompt). The API renders
        # tools -> system -> messages, so a cache_control breakpoint on the last
        # system block caches the tool schemas too. This is re-sent on every
        # request and every tool-loop round, so caching it cuts input cost ~80-90%.
        kwargs: dict = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": [
                {"type": "text", "text": self._system, "cache_control": {"type": "ephemeral"}}
            ],
            "messages": self._messages,
        }
        if tools:
            kwargs["tools"] = tools
        if self._thinking and self._thinking != "disabled":
            kwargs["thinking"] = {"type": self._thinking}
        else:
            # Explicitly off keeps Sonnet 5 fast (it runs adaptive if omitted).
            kwargs["thinking"] = {"type": "disabled"}
        return client.messages.create(**kwargs)

    def chat(self, user_text: str) -> str:
        """Process one spoken command; return the text Jarvis should speak."""
        user_text = (user_text or "").strip()
        if not user_text:
            return ""

        client = self._get_client()
        tools = self._registry.schemas()
        self._messages.append({"role": "user", "content": user_text})

        for _ in range(_MAX_TOOL_ROUNDS):
            response = self._create(client, tools)
            _log_usage(response.usage)

            if response.stop_reason == "refusal":
                self._messages.append({"role": "assistant", "content": response.content})
                return "I'm sorry sir, I can't help with that."

            self._messages.append({"role": "assistant", "content": response.content})

            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if not tool_uses:
                return _text_of(response)

            tool_results = []
            for block in tool_uses:
                log.info("Tool call: %s(%s)", block.name, block.input)
                result_text, is_error = self._registry.dispatch(
                    block.name, block.input, context=self._context
                )
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result_text or "(done)",
                        "is_error": is_error,
                    }
                )
            self._messages.append({"role": "user", "content": tool_results})

        log.warning("Hit tool-round cap without a final answer.")
        return "That took more steps than I expected, sir. Shall we try again?"


def _text_of(response) -> str:
    return " ".join(b.text for b in response.content if b.type == "text").strip()


def _log_usage(usage) -> None:
    """Show token usage so cache hits are visible (cached tokens cost ~10%)."""
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    log.info(
        "tokens: input=%d cache_write=%d cache_read=%d output=%d",
        usage.input_tokens, write, read, usage.output_tokens,
    )


if __name__ == "__main__":
    # Text-only REPL to exercise the brain + tools without any audio.
    logging.basicConfig(level=logging.INFO)
    from jarvis.brain.registry import registry
    from jarvis.config import Config
    from jarvis.tools import load_all_tools

    load_all_tools()
    cfg = Config.load()
    brain = ClaudeBrain(cfg, registry)
    print(f"JARVIS brain online ({cfg.brain.model}). Type a command, or 'quit'.")
    try:
        while True:
            user = input("you> ").strip()
            if user.lower() in {"quit", "exit"}:
                break
            print("jarvis>", brain.chat(user))
    except (EOFError, KeyboardInterrupt):
        print()
