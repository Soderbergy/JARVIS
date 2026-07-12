"""Entry point:  python -m jarvis.main

Boots the pipeline (wake word -> STT -> Claude -> TTS) and, if enabled in
config, the Discord voice-output bot.
"""

from __future__ import annotations

import logging

from jarvis.config import Config
from jarvis.pipeline import Pipeline


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Quiet down noisy third-party loggers.
    for noisy in ("httpx", "urllib3", "faster_whisper", "discord"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> None:
    _setup_logging()
    cfg = Config.load()
    pipeline = Pipeline(cfg)

    # Optional: start the Discord voice bot so calls can hear Jarvis.
    if bool(cfg.discord.get("enabled", False)):
        try:
            from jarvis.discord_bot.bot import start_discord_bot

            start_discord_bot(cfg, pipeline.context)
        except Exception:  # noqa: BLE001 - Discord is optional; keep Jarvis running
            logging.getLogger(__name__).exception("Could not start Discord bot.")

    try:
        pipeline.run()
    except KeyboardInterrupt:
        print("\nShutting down. Goodbye, sir.")


if __name__ == "__main__":
    main()
