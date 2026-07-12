"""Discord bot that plays Jarvis's voice into a voice channel.

The bot registers a :class:`DiscordOutput` with the pipeline's ``AudioSink``, so
whenever Jarvis speaks, the same PCM stream that hits the local speakers is also
resampled (24 kHz mono -> 48 kHz stereo, what Discord wants) and streamed into
the connected voice channel. Everyone in the call hears Jarvis; the user's own
mic still carries their voice normally.

Text commands (default prefix ``!jarvis``):
    !jarvis join    -> join the configured voice channel
    !jarvis leave   -> leave it
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading

import discord
import numpy as np

log = logging.getLogger(__name__)

_FRAME_BYTES = 3840  # 20 ms of 48 kHz 16-bit stereo


def start_discord_bot(cfg, context) -> None:
    """Launch the Discord bot on a background thread (non-blocking)."""
    import discord
    from discord.ext import commands

    token = cfg.secrets.discord_bot_token
    cfg.secrets.require("discord_bot_token")
    channel_id = int(cfg.discord.get("voice_channel_id", 0))
    user_id = int(cfg.discord.get("user_id", 0) or 0)
    prefix = str(cfg.discord.get("command_prefix", "!jarvis "))
    routing = context.routing

    intents = discord.Intents.default()
    intents.message_content = True
    intents.voice_states = True  # needed to detect when you're in the call
    bot = commands.Bot(command_prefix=prefix, intents=intents)
    state: dict = {"output": None}

    async def _join(channel):
        vc = channel.guild.voice_client
        if vc is None:
            vc = await channel.connect()
        elif vc.channel.id != channel.id:
            await vc.move_to(channel)
        if state["output"] is None:  # register the sink output exactly once
            output = DiscordOutput(vc, bot.loop, routing)
            context.sink.add(output)
            state["output"] = output
        else:
            state["output"].bind(vc)  # followed the user to a new channel
        return vc

    def _user_in(channel) -> bool:
        """True when the tracked user is connected to ``channel``.

        Uses ``voice_states`` rather than ``members`` on purpose: ``members``
        resolves each id against the guild member cache, which is empty without
        the privileged Server Members intent (we only request ``voice_states``).
        ``voice_states`` is populated straight from the voice-state cache, so it
        sees the user even when we booted while they were already in the call.
        """
        if channel is None or not user_id:
            return False
        voice_states = getattr(channel, "voice_states", None)
        if voice_states is not None:
            return user_id in voice_states
        return any(m.id == user_id for m in channel.members)

    @bot.event
    async def on_ready():
        log.info("Discord bot online as %s.", bot.user)
        if not discord.opus.is_loaded():
            try:
                discord.opus._load_default()
            except Exception:  # noqa: BLE001
                log.warning("Opus codec not loaded — Jarvis won't be audible in Discord.")
        if channel_id:
            channel = bot.get_channel(channel_id)
            if channel is not None:
                await _join(channel)
                routing.user_in_voice = _user_in(channel)
                log.info("Auto-joined voice channel %s.", channel)

    @bot.event
    async def on_voice_state_update(member, before, after):
        # Only react to the configured user's movements.
        if not user_id or member.id != user_id:
            return
        if after.channel is not None:
            # You're in a voice channel — follow you in and route Jarvis there.
            await _join(after.channel)
            routing.user_in_voice = True
            log.info("You joined %s — routing Jarvis to the call.", after.channel.name)
        else:
            # You left voice entirely — fall back to the local speakers.
            routing.user_in_voice = False
            log.info("You left voice — routing Jarvis back to the local speakers.")

    @bot.command(name="join")
    async def join_cmd(ctx):
        target = None
        if ctx.author.voice and ctx.author.voice.channel:
            target = ctx.author.voice.channel
        elif channel_id:
            target = bot.get_channel(channel_id)
        if target is None:
            await ctx.send("Join a voice channel first, or set discord.voice_channel_id.")
            return
        await _join(target)
        routing.user_in_voice = _user_in(target)
        await ctx.send(f"Joined {target.name}. Jarvis can be heard here now.")

    @bot.command(name="leave")
    async def leave_cmd(ctx):
        vc = ctx.guild.voice_client
        if state["output"] is not None:
            context.sink.remove(state["output"])
            state["output"] = None
        if vc is not None:
            await vc.disconnect()
        routing.user_in_voice = False
        await ctx.send("Left the voice channel.")

    def _run():
        asyncio.set_event_loop(asyncio.new_event_loop())
        bot.run(token)

    threading.Thread(target=_run, daemon=True, name="discord-bot").start()
    log.info("Discord bot starting in the background.")


class DiscordOutput:
    """An AudioSink output that streams PCM into a Discord voice channel.

    Gated by :class:`jarvis.state.Routing`: the sink only drives this output when
    ``routing.discord_active()`` — i.e. you're in the call and secret mode is off.
    """

    def __init__(self, voice_client, loop, routing):
        self._vc = voice_client
        self._loop = loop
        self._routing = routing
        self._source: _QueueSource | None = None

    def active(self) -> bool:
        return self._routing.discord_active() and self._vc is not None and self._vc.is_connected()

    def bind(self, voice_client) -> None:
        """Point at a new voice client (e.g. after following you to a channel)."""
        self._vc = voice_client

    def begin(self, sample_rate: int, channels: int) -> None:
        self._source = _QueueSource(sample_rate, channels)
        if self._vc and self._vc.is_connected():
            asyncio.run_coroutine_threadsafe(self._play(self._source), self._loop)

    async def _play(self, source):
        try:
            # Wait for any previous utterance to finish, then play this one.
            while self._vc.is_playing():
                await asyncio.sleep(0.05)
            if not self._vc.is_connected():
                log.warning("Discord voice not connected; skipping playback.")
                return
            self._vc.play(source, after=_after_play)
        except Exception:  # noqa: BLE001 - otherwise the error is swallowed
            log.exception("Discord playback failed.")

    def write(self, pcm: bytes) -> None:
        if self._source is not None:
            self._source.feed(pcm)

    def end(self) -> None:
        if self._source is not None:
            self._source.finish()


def _resample_to_48k_stereo(pcm: bytes, sample_rate: int) -> bytes:
    """Convert mono 16-bit PCM at ``sample_rate`` to 48 kHz 16-bit stereo."""
    if not pcm:
        return b""
    mono = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if sample_rate != 48_000:
        n_out = max(1, round(len(mono) * 48_000 / sample_rate))
        x_old = np.linspace(0.0, 1.0, num=len(mono), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
        mono = np.interp(x_new, x_old, mono)
    mono_i16 = mono.astype(np.int16)
    stereo = np.repeat(mono_i16, 2)  # L,R = same sample
    return stereo.tobytes()


def _after_play(error) -> None:
    if error:
        log.error("Discord audio player stopped with error: %s", error)


class _QueueSource(discord.AudioSource):
    """A discord.AudioSource that reads 20 ms frames from a fed byte queue."""

    def __init__(self, sample_rate: int, channels: int):
        super().__init__()
        # channels is always 1 from our TTS; kept for interface symmetry.
        self._sr = sample_rate
        self._q: "queue.Queue[bytes | None]" = queue.Queue()
        self._buf = bytearray()
        self._done = False

    def feed(self, pcm: bytes) -> None:
        self._q.put(_resample_to_48k_stereo(pcm, self._sr))

    def finish(self) -> None:
        self._q.put(None)

    # discord.AudioSource interface -----------------------------------------
    def is_opus(self) -> bool:
        return False

    def read(self) -> bytes:
        while len(self._buf) < _FRAME_BYTES and not self._done:
            try:
                chunk = self._q.get(timeout=0.02)
            except queue.Empty:
                break
            if chunk is None:
                self._done = True
            else:
                self._buf.extend(chunk)

        if len(self._buf) >= _FRAME_BYTES:
            frame = bytes(self._buf[:_FRAME_BYTES])
            del self._buf[:_FRAME_BYTES]
            return frame
        if self._done:
            if self._buf:  # final partial frame, padded with silence
                frame = bytes(self._buf) + b"\x00" * (_FRAME_BYTES - len(self._buf))
                self._buf.clear()
                return frame
            return b""  # signals end of playback
        # Awaiting more audio during generation — emit silence to stay alive.
        return b"\x00" * _FRAME_BYTES

    def cleanup(self) -> None:
        self._buf.clear()
