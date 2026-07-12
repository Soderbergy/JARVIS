"""Configuration loader.

Merges non-secret preferences from ``config.yaml`` with secrets from ``.env``
and exposes them through a single ``Config`` object with attribute access:

    cfg = Config.load()
    cfg.brain.model            # from config.yaml
    cfg.secrets.anthropic_api_key  # from .env / environment

Every setting has a sensible built-in default, so a missing config.yaml (or a
missing key within it) will not crash Jarvis — only missing *secrets* will,
and only when the component that needs them is actually used.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

# Repo root = parent of this file's package directory.
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


class Section:
    """Read-only attribute view over a dict, with dotted access and .get()."""

    def __init__(self, data: dict[str, Any]):
        self._data = dict(data or {})

    def __getattr__(self, name: str) -> Any:
        try:
            value = self._data[name]
        except KeyError as exc:  # pragma: no cover - defensive
            raise AttributeError(name) from exc
        return Section(value) if isinstance(value, dict) else value

    def get(self, name: str, default: Any = None) -> Any:
        value = self._data.get(name, default)
        return Section(value) if isinstance(value, dict) else value

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return f"Section({self._data!r})"


@dataclass
class Secrets:
    anthropic_api_key: str = ""
    picovoice_access_key: str = ""
    elevenlabs_api_key: str = ""
    discord_bot_token: str = ""
    bungie_api_key: str = ""
    bungie_client_id: str = ""
    bungie_client_secret: str = ""

    def require(self, *names: str) -> None:
        """Raise a clear error if any named secret is empty."""
        missing = [n for n in names if not getattr(self, n, "")]
        if missing:
            env_names = ", ".join(n.upper() for n in missing)
            raise RuntimeError(
                f"Missing required secret(s): {env_names}. "
                f"Add them to your .env file (see .env.example)."
            )


# Defaults mirror config.yaml so the app runs even if the file is absent.
_DEFAULTS: dict[str, Any] = {
    "brain": {
        "model": "claude-sonnet-5",
        "max_tokens": 1024,
        "thinking": "disabled",  # "disabled" for speed; "adaptive" to reason more
        "system_prompt": (
            "You are JARVIS, a concise, witty AI assistant that controls the "
            "user's Windows PC through the provided tools. Your replies are "
            "spoken aloud, so keep them short and avoid markdown or lists."
        ),
    },
    "wakeword": {
        "engine": "openwakeword",  # "openwakeword" (free, no key) or "porcupine"
        "model": "hey_jarvis",     # openWakeWord model -> phrase "Hey Jarvis"
        "threshold": 0.5,          # openWakeWord detection score (0..1)
        "keyword": "jarvis",       # Porcupine keyword (only if engine=porcupine)
        "sensitivity": 0.5,        # Porcupine sensitivity
    },
    "stt": {
        "model_size": "base.en",
        "device": "auto",
        "compute_type": "auto",
        "silence_seconds": 1.0,
        "max_record_seconds": 15,
    },
    "tts": {
        "voice_id": "",
        "model_id": "eleven_turbo_v2_5",
        "ack_on_wake": "Yes sir?",
    },
    "discord": {
        "enabled": False,
        "guild_id": 0,
        "voice_channel_id": 0,
        "command_prefix": "!jarvis ",
    },
    "destiny": {"redirect_url": "https://localhost:4443/callback"},
    "audio": {"input_device": None, "output_device": None},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


@dataclass
class Config:
    brain: Section
    wakeword: Section
    stt: Section
    tts: Section
    discord: Section
    destiny: Section
    audio: Section
    secrets: Secrets
    root: Path = field(default=ROOT)
    data_dir: Path = field(default=DATA_DIR)

    @classmethod
    def load(cls, config_path: Path | None = None) -> "Config":
        load_dotenv(ROOT / ".env")

        path = config_path or (ROOT / "config.yaml")
        user_cfg: dict[str, Any] = {}
        if path.exists():
            with open(path, "r", encoding="utf-8") as fh:
                user_cfg = yaml.safe_load(fh) or {}

        merged = _deep_merge(_DEFAULTS, user_cfg)

        secrets = Secrets(
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            picovoice_access_key=os.getenv("PICOVOICE_ACCESS_KEY", ""),
            elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", ""),
            discord_bot_token=os.getenv("DISCORD_BOT_TOKEN", ""),
            bungie_api_key=os.getenv("BUNGIE_API_KEY", ""),
            bungie_client_id=os.getenv("BUNGIE_CLIENT_ID", ""),
            bungie_client_secret=os.getenv("BUNGIE_CLIENT_SECRET", ""),
        )

        DATA_DIR.mkdir(exist_ok=True)

        return cls(
            brain=Section(merged["brain"]),
            wakeword=Section(merged["wakeword"]),
            stt=Section(merged["stt"]),
            tts=Section(merged["tts"]),
            discord=Section(merged["discord"]),
            destiny=Section(merged["destiny"]),
            audio=Section(merged["audio"]),
            secrets=secrets,
        )


if __name__ == "__main__":
    cfg = Config.load()
    print("Loaded config:")
    print("  brain.model      =", cfg.brain.model)
    print("  wakeword.keyword =", cfg.wakeword.keyword)
    print("  stt.model_size   =", cfg.stt.model_size)
    have = [k for k in vars(cfg.secrets) if getattr(cfg.secrets, k)]
    print("  secrets present  =", have or "(none — copy .env.example to .env)")
