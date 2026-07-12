# JARVIS

A voice-activated, Iron-Man-style AI assistant for Windows. Say **"Hey Jarvis"**,
speak a command, and it understands you with Claude, runs functions on your PC,
and talks back — with an optional Discord bot so a voice call hears it too.

```
 "Hey Jarvis" ─▶  wake word  ─▶  speech-to-text  ─▶  Claude (+ tools)  ─▶  spoken reply
   (openWakeWord)    (faster-whisper)      (Anthropic)      (ElevenLabs → speakers + Discord)
```

## What it can do (v1)

- **Open apps, files & folders** — "open Spotify", "open my downloads folder"
- **System control** — volume, media play/pause/next, lock screen, screenshots
- **Web answers** — "what's the weather like in Boston" (searches the web)
- **Timers & time** — "set a timer for 10 minutes", "what time is it"
- **Destiny 2** (via Bungie's official API) — a lot:
  - Gear: "what's my light level", "transfer my Gjallarhorn to my Titan and equip it"
  - Best/highest-light: "equip my best hand cannon on my Hunter"
  - Search: "what exotics do I have", "list my hand cannons"
  - Vault & currencies: "how full is my vault", "how much glimmer do I have"
  - Character stats: "what's my Titan's resilience"
  - This week: "what's the Nightfall this week", "what's Xûr selling"
  - Postmaster: "what's in my postmaster", "pull my enhancement cores", "empty my postmaster"
  - In-game loadouts: "what loadouts does my Warlock have", "equip loadout 3", "save this as loadout 4"
  - Max power: "equip my highest power gear on my Hunter"
  - Bulk moves: "vault all my exotics", "move all my hand cannons to my Hunter"
  - Randomizers: "randomize my Titan's weapons", "randomize my subclass"
  - Inspect: "what perks are on my Fatebringer"

  Voice-friendly touches: fuzzy item-name matching (so speech mis-hears still
  resolve), "best/highest-light" selection, and short-lived profile caching so
  multi-step commands stay fast.
- **Discord** — joins a voice channel so everyone on the call hears Jarvis

Every capability is a self-registering *tool*. Adding a new one is just dropping
a file in `jarvis/tools/` — see [Extending](#extending-jarvis).

## Requirements

- **Windows 11**, **Python 3.11–3.13** (3.13 recommended; 3.14 wheels are still catching up)
- **FFmpeg** on your PATH — only needed for the Discord feature
  ([download](https://www.gyan.dev/ffmpeg/builds/), add the `bin` folder to PATH)
- API keys (all have free tiers except pay-as-you-go Anthropic):

  | Service | For | Get a key |
  |---|---|---|
  | Anthropic | The brain (Claude) | https://console.anthropic.com/ |
  | ElevenLabs | The voice | https://elevenlabs.io/app/settings/api-keys |
  | Discord | Voice bot (optional) | https://discord.com/developers/applications |
  | Bungie | Destiny 2 (optional) | https://www.bungie.net/en/Application |

  The **"Hey Jarvis" wake word needs no key** — it uses openWakeWord, which runs
  locally and downloads its model on first launch. (Prefer Picovoice's "Jarvis"
  keyword instead? Set `wakeword.engine: porcupine` in `config.yaml` and add a
  free `PICOVOICE_ACCESS_KEY` from https://console.picovoice.ai/.)

## Setup

```powershell
# 1. Create a virtual environment (Python 3.13)
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Add your keys
copy .env.example .env
notepad .env          # paste in your keys

# 4. Run it
python -m jarvis.main
```

Then say **"Hey Jarvis"** and give a command. Press `Ctrl+C` to stop.

Tune behavior (voice, model, wake-word sensitivity, Discord/Destiny settings) in
[`config.yaml`](config.yaml).

## Try each piece on its own

Each module runs standalone for quick testing:

```powershell
python -m jarvis.config              # confirm config + which secrets are set
python -m jarvis.audio.tts "Hello sir."   # test the ElevenLabs voice
python -m jarvis.audio.wakeword      # say "Hey Jarvis" and watch it trigger
python -m jarvis.audio.stt           # speak a sentence, see the transcript
python -m jarvis.brain.claude_brain  # text chat with the brain + tools (no audio)
```

The text REPL (`claude_brain`) is the fastest way to exercise tools without a mic.

## Discord (optional)

1. Create an application + bot at the Discord Developer Portal; copy the **bot
   token** into `.env` as `DISCORD_BOT_TOKEN`.
2. Enable the **Message Content Intent** (Bot → Privileged Gateway Intents).
3. Invite the bot to your server with the **Connect** and **Speak** voice
   permissions.
4. In `config.yaml`, set `discord.enabled: true` and your `guild_id` /
   `voice_channel_id` / `user_id` (your own Discord user id).
5. Make sure **FFmpeg** is installed and on PATH.

The bot auto-joins the configured channel on startup; or use `!jarvis join` /
`!jarvis leave` in any text channel.

**Smart voice routing (no double audio).** When *you* (identified by
`discord.user_id`) are in a voice channel, Jarvis routes his voice **only to
Discord** — your headset already hears the call, so the local speakers stay
quiet and you never hear him twice. He also **follows you** between voice
channels. When you leave voice, he goes back to the local speakers.

**Secret mode.** Say *"Jarvis, secret mode on"* (or "go quiet in Discord") and
he'll speak **only on your local speakers**, staying silent in the call until
you say *"secret mode off"* — handy for a private reply while still connected.

## Destiny 2 (optional)

1. Create an app at the [Bungie developer portal](https://www.bungie.net/en/Application).
   - **OAuth Client Type:** Confidential
   - **Redirect URL:** exactly `https://localhost:4443/callback` (match
     `destiny.redirect_url` in `config.yaml`)
   - **Scopes:** *Move or equip Destiny gear* and *Read your Destiny vault and
     inventory*. Also tick *Read Destiny Vendors and Advisors* if you want the
     "what's Xûr selling" feature — without it, gear/vault/loadout tools still
     work but the Xûr check will report it needs that scope.
2. Put `BUNGIE_API_KEY`, `BUNGIE_CLIENT_ID`, and `BUNGIE_CLIENT_SECRET` in `.env`.
3. The first Destiny command opens your browser to approve access (your browser
   will warn about the self-signed localhost cert once — that's expected). Tokens
   are cached in `data/` and refreshed automatically.

Then: *"Jarvis, transfer my Gjallarhorn to my Titan and equip it."*

## Extending Jarvis

Add a capability in one file:

```python
# jarvis/tools/mytools.py
from jarvis.tools.base import tool, NO_ARGS

@tool("flip_coin", "Flip a coin and report heads or tails.", NO_ARGS)
def flip_coin() -> str:
    import random
    return "Heads." if random.random() < 0.5 else "Tails."
```

Then add `"jarvis.tools.mytools"` to `_MODULES` in
[`jarvis/tools/__init__.py`](jarvis/tools/__init__.py). Claude will discover and
call it automatically. Handlers can add a `context` parameter to reach config or
call `context.speak(...)`.

## Project layout

```
jarvis/
  main.py            entry point
  config.py          loads config.yaml + .env
  pipeline.py        wake -> stt -> brain -> tts loop + shared Context
  audio/             wakeword, stt, tts, sink (output fan-out)
  brain/             claude_brain (tool-use loop), registry
  tools/             apps, system, web, productivity, destiny/
  discord_bot/       voice-channel output
```

## Notes

- **Latency:** ~1.5–3s from finishing your command to hearing the reply. Whisper
  on a GPU and the fast Claude/ElevenLabs models keep it conversational.
- **GPU speech-to-text (optional):** `stt.device: auto` uses your NVIDIA GPU if
  the CUDA libraries are present, and otherwise **falls back to CPU
  automatically** (CPU is the safe default and works everywhere). To actually run
  Whisper on the GPU, install the CUDA 12 runtime libs into the venv:
  `pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`. To skip the ~2s GPU probe at
  startup, set `stt.device: cpu` in `config.yaml`.
- **Privacy:** wake-word and speech-to-text run **locally**; only your
  transcribed command text goes to Claude, and reply text to ElevenLabs.
- `.env` and `data/` (tokens, caches) are git-ignored — never commit them.
