"""System control: volume, media keys, lock, and screenshots (Windows)."""

from __future__ import annotations

import ctypes
import logging
from datetime import datetime

from jarvis.config import DATA_DIR
from jarvis.tools.base import tool

log = logging.getLogger(__name__)

# Virtual-key codes for media / volume keys.
_VK = {
    "play_pause": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}
_KEYEVENTF_KEYUP = 0x0002


def _tap_key(vk: int) -> None:
    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


@tool(
    "set_volume",
    "Set the system master volume to a percentage from 0 to 100.",
    {
        "type": "object",
        "properties": {
            "percent": {
                "type": "integer",
                "description": "Volume level, 0 (silent) to 100 (max).",
            }
        },
        "required": ["percent"],
    },
)
def set_volume(percent: int) -> str:
    level = max(0, min(100, int(percent)))
    try:
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume = interface.QueryInterface(IAudioEndpointVolume)
        volume.SetMasterVolumeLevelScalar(level / 100.0, None)
        return f"Volume set to {level} percent."
    except Exception as exc:  # noqa: BLE001
        log.exception("Failed to set volume")
        return f"I couldn't change the volume: {exc}"


@tool(
    "media_control",
    "Control media playback or volume via the keyboard media keys. "
    "Actions: play_pause, next, previous, stop, volume_up, volume_down, mute.",
    {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(_VK.keys()),
                "description": "The media/volume action to perform.",
            }
        },
        "required": ["action"],
    },
)
def media_control(action: str) -> str:
    vk = _VK.get((action or "").strip().lower())
    if vk is None:
        return f"I don't know the media action {action!r}."
    _tap_key(vk)
    return f"Done: {action.replace('_', ' ')}."


@tool(
    "lock_screen",
    "Lock the Windows session (requires the password to get back in).",
    {"type": "object", "properties": {}, "required": []},
)
def lock_screen() -> str:
    ctypes.windll.user32.LockWorkStation()
    return "Locking the screen."


@tool(
    "take_screenshot",
    "Capture the screen to a PNG file in the data folder and report where it saved.",
    {"type": "object", "properties": {}, "required": []},
)
def take_screenshot() -> str:
    try:
        import mss

        DATA_DIR.mkdir(exist_ok=True)
        out = DATA_DIR / f"screenshot-{datetime.now():%Y%m%d-%H%M%S}.png"
        with mss.mss() as sct:
            sct.shot(mon=-1, output=str(out))
        return f"Screenshot saved to {out}."
    except Exception as exc:  # noqa: BLE001
        log.exception("Screenshot failed")
        return f"I couldn't take a screenshot: {exc}"
