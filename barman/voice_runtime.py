"""Discord adapter for opt-in, half-duplex voice conversations."""
from __future__ import annotations

import asyncio
import io
import inspect
import logging
import math
import struct
from pathlib import Path
import time

from .dialogue import DialogueMemory
from .voice import PCMBuffer, parse_settings, pcm_wav

log = logging.getLogger(__name__)


def _receiver():
    from importlib.metadata import distribution
    # The upstream extension lacks DAVE receive support. Require our documented fork.
    distribution('discord-ext-voice-recv-dave')
    import davey  # noqa: F401
    from discord.ext import voice_recv
    if not voice_recv.opus.has_dave:
        raise RuntimeError('DAVE unavailable')
    return voice_recv


class VoiceSession:
    def __init__(self, controller, client, api):
        self.controller, self.client, self.api = controller, client, api
        self.channel = client.channel
        self.guild = self.channel.guild
        self.channel_id = self.channel.id
        self.buffer = PCMBuffer()
        self.memory = DialogueMemory()
        self.recent_replies = {}
        self.busy, self.active = False, True
        self.last_activity = time.monotonic()
        self.task = None

    def connected(self):
        return (self.active and self.controller.session is self
                and self.client.is_connected() and self.client.channel.id == self.channel_id
                and self.controller.in_scope(self.guild))

    def participants(self):
        return [m for m in self.channel.members if not m.bot
                and getattr(getattr(getattr(m, 'voice', None), 'channel', None), 'id', None) == self.channel_id]

    def valid(self, uid):
        return self.connected() and any(m.id == uid for m in self.participants())

    def attention_context(self, uid):
        now = time.monotonic()
        self.recent_replies = {key: stamp for key, stamp in self.recent_replies.items() if now - stamp <= 45}
        names = {n.strip()[:80] for n in self.controller.env.get('BARMAN_VOICE_NAMES', 'бармен,барменша').split(',') if n.strip()}
        for actor in (self.controller.bot.user, getattr(self.guild, 'me', None)):
            for field in ('name', 'display_name', 'global_name', 'nick'):
                name = getattr(actor, field, None)
                if isinstance(name, str) and name.strip():
                    names.add(name.strip()[:80])
        return {'bot_names': sorted(names)[:12], 'other_humans': max(0, len(self.participants()) - 1),
                'recent_reply': uid in self.recent_replies}

    def receive(self, user, data):
        # Called from the receiver thread. Buffering is bounded and thread-safe;
        # no per-packet event-loop tasks or network calls are created here.
        if user is None or user.bot or self.busy or not self.valid(user.id):
            return
        self.buffer.feed(user.id, data.pcm)

    async def run(self):
        while self.active:
            await asyncio.sleep(.1)
            if not self.connected() or not self.participants() or time.monotonic() - self.last_activity > 300:
                await self.controller.close(expected=self)
                return
            turns = self.buffer.ready()
            if turns:
                # One turn at a time. Overlapping speakers are never mixed or queued.
                await self.respond(*turns[0])

    async def acknowledge(self, uid):
        """A local 180ms chime; no provider request or saved audio."""
        if not self.valid(uid):
            return
        frames = bytearray()
        count = 8640  # 48 kHz, stereo signed 16-bit PCM.
        for i in range(count):
            envelope = min(1.0, i / 480, (count - 1 - i) / 960)
            sample = round(2600 * envelope * math.sin(2 * math.pi * 880 * i / 48000))
            frames.extend(struct.pack('<hh', sample, sample))
        source = self.controller.discord.PCMAudio(io.BytesIO(frames))
        loop = asyncio.get_running_loop()
        done = loop.create_future()

        def finish(error):
            def resolve():
                if not done.done():
                    if error:
                        done.set_exception(RuntimeError('voice_cue_failed'))
                    else:
                        done.set_result(None)
            if not loop.is_closed():
                loop.call_soon_threadsafe(resolve)

        try:
            self.client.play(source, after=finish)
            await asyncio.wait_for(done, timeout=3)
        finally:
            try:
                getattr(self.client, 'stop_playing', self.client.stop)()
            finally:
                source.cleanup()

    async def respond(self, uid, pcm):
        if self.busy or not self.valid(uid):
            return
        self.busy = True
        self.buffer.clear()
        key = (self.guild.id, self.channel_id, uid)
        source = None
        try:
            async with asyncio.timeout(120):
                text = await self.api.transcribe(pcm_wav(pcm))
                if not self.valid(uid):
                    return
                addressed = await self.api.addressed(text, self.memory.history(key),
                                                     voice_context=self.attention_context(uid))
                if addressed is not True:
                    return
                if not self.valid(uid):
                    return
                try:
                    await self.acknowledge(uid)
                except Exception:
                    log.warning('barman: voice cue failed')
                if not self.valid(uid):
                    return
                answer = await self.api.reply(text, self.memory.history(key))
                if answer is None:
                    return
                if not self.valid(uid):
                    return
                self.last_activity = time.monotonic()
                audio = await self.api.speak(answer)
                if not self.valid(uid):
                    return
                pending_source = self.controller.source_factory(audio)
                source = await pending_source if inspect.isawaitable(pending_source) else pending_source
                if not self.valid(uid):
                    return
                loop = asyncio.get_running_loop()
                done = loop.create_future()

                def finish(error):
                    def resolve():
                        if not done.done():
                            if error:
                                done.set_exception(RuntimeError('voice_playback_failed'))
                            else:
                                done.set_result(None)
                    if not loop.is_closed():
                        loop.call_soon_threadsafe(resolve)

                self.client.play(source, after=finish)
                await asyncio.wait_for(done, timeout=60)
                if self.valid(uid):
                    self.memory.remember(key, text, answer)
                    self.recent_replies[uid] = time.monotonic()
        except asyncio.CancelledError:
            raise
        except Exception:
            # No provider payloads, transcript, SDK identifiers, or credentials in logs.
            log.warning('barman: voice turn failed')
        finally:
            if source is not None:
                try:
                    getattr(self.client, 'stop_playing', self.client.stop)()
                except Exception:
                    log.warning('barman: voice player stop failed')
                try:
                    source.cleanup()
                except Exception:
                    log.warning('barman: voice source cleanup failed')
            self.buffer.clear()
            self.busy = False

    async def stop(self):
        self.active = False
        self.buffer.clear()
        self.memory = DialogueMemory()
        try:
            self.client.stop()
        except Exception:
            log.warning('barman: voice reader stop failed')
        finally:
            if self.task and self.task is not asyncio.current_task():
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            try:
                await asyncio.wait_for(self.client.disconnect(force=True), timeout=10)
            except Exception:
                log.warning('barman: voice disconnect failed')


class VoiceController:
    def __init__(self, bot, env, home, discord, *, receiver=None, api=None, source_factory=None):
        self.bot, self.env, self.home, self.discord = bot, env, Path(home), discord
        self.settings = parse_settings(env)
        self.receiver, self.api = receiver, api
        self.source_factory = source_factory or self._source
        self.session = None
        self.lock = asyncio.Lock()

    async def _source(self, audio):
        # Decode before playback: discord.py's threaded pipe writer can raise
        # BrokenPipeError during early stop. PCM playback owns no child process.
        process = await asyncio.create_subprocess_exec(
            'ffmpeg', '-nostdin', '-loglevel', 'error', '-protocol_whitelist', 'pipe,fd',
            '-f', self.settings.tts_format, '-i', 'pipe:0', '-t', '60',
            '-f', 's16le', '-ar', '48000', '-ac', '2', 'pipe:1',
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            pcm, _ = await asyncio.wait_for(process.communicate(audio), timeout=15)
            if process.returncode or not 3840 <= len(pcm) <= 60 * 192000 or len(pcm) % 4:
                raise RuntimeError('invalid_voice_pcm')
            return self.discord.PCMAudio(io.BytesIO(pcm))
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()

    def in_scope(self, guild):
        scope = self.bot.get_channel(self.settings.scope_channel) if self.settings else None
        return bool(guild and scope and getattr(getattr(scope, 'guild', None), 'id', None) == guild.id)

    def authorized(self, guild, member):
        return (self.settings is not None and self.in_scope(guild) and member is not None
                and not member.bot and member.id in self.settings.users
                and getattr(getattr(member, 'guild', None), 'id', None) == guild.id)

    async def join(self, guild, member):
        if not self.authorized(guild, member):
            return 'Голосовой режим для тебя недоступен.'
        channel = getattr(getattr(member, 'voice', None), 'channel', None)
        if (not isinstance(channel, self.discord.VoiceChannel) or channel.id not in self.settings.channels
                or channel.guild.id != guild.id):
            return 'Сначала зайди в разрешённый голосовой канал.'
        perms = channel.permissions_for(guild.me)
        if not all((perms.view_channel, perms.connect, perms.speak)):
            return 'Мне нужны права видеть канал, подключаться и говорить.'
        if not self.bot.intents.voice_states:
            return 'Для голосового режима нужен intent Voice States; требуется настройка шлюза.'
        async with self.lock:
            if self.session or guild.voice_client:
                return 'Я уже подключена к голосовому каналу. Сначала вызови /голос выйти.'
            client = None
            try:
                receiver = self.receiver or _receiver()
                api = self.api
                from .voice_companion import enabled
                companion = enabled(self.env)
                if api is None:
                    from .voice_api import OpenRouterVoice
                    from .rubi_discord import is_rubi_soul
                    soul = (self.home / "SOUL.md").read_text(encoding="utf-8")
                    if is_rubi_soul(soul):
                        soul = (self.home / "VOICE_SOUL.md").read_text(encoding="utf-8")
                    if companion:
                        from .voice_companion import CompanionAPI
                        api = CompanionAPI(self.env, self.settings, soul)
                    else:
                        api = OpenRouterVoice(self.env, self.settings, soul)
                client = await channel.connect(cls=receiver.VoiceRecvClient, timeout=20, reconnect=False,
                                               self_deaf=False, self_mute=False)
                if companion:
                    from .voice_companion import CompanionSession
                    session = CompanionSession(self, client, api)
                else:
                    session = VoiceSession(self, client, api)
                self.session = session
                # Permission/cache can change during connection setup.
                if not session.valid(member.id):
                    raise RuntimeError('voice_access_changed')

                def receive_ended(error):
                    if error and not loop.is_closed():
                        loop.call_soon_threadsafe(lambda: asyncio.create_task(self.close(expected=session)))

                loop = asyncio.get_running_loop()
                client.listen(receiver.BasicSink(session.receive), after=receive_ended)
                session.task = asyncio.create_task(session.run())
                if companion:
                    return ('Эксперимент GPT Audio включён. Я слушаю общую беседу и сама выбираю, когда вступить. '
                            'Голоса передаются в OpenRouter, запись на диск не ведётся. Выход: /голос выйти.')
                return ('Я в канале. Речь участников передаётся в OpenRouter для распознавания '
                        'и ответа; запись на диск не ведётся. Говорите по очереди. Выход: /голос выйти.')
            except (Exception, asyncio.CancelledError) as error:
                log.warning('barman: voice connection unavailable')
                session, self.session = self.session, None
                if session:
                    await session.stop()
                else:
                    # discord.py registers the voice client before the handshake;
                    # connect() can fail/cancel before assigning our local variable.
                    client = client or guild.voice_client
                if not session and client:
                    try:
                        await asyncio.wait_for(client.disconnect(force=True), timeout=10)
                    except Exception:
                        log.warning('barman: voice cleanup failed')
                if isinstance(error, asyncio.CancelledError):
                    raise
                return 'Не удалось подключить голос. Проверь голосовые зависимости, FFmpeg и настройки.'

    async def leave(self, guild, member):
        if not self.authorized(guild, member):
            return 'Голосовой режим для тебя недоступен.'
        session = self.session
        if session and getattr(getattr(getattr(member, 'voice', None), 'channel', None), 'id', None) != session.channel_id:
            return 'Команду выхода нужно вызвать из моего голосового канала.'
        await self.close()
        return 'Вышла из голосового канала.'

    async def close(self, *, expected=None):
        async with self.lock:
            if expected is not None and self.session is not expected:
                return
            session, self.session = self.session, None
            if session:
                await session.stop()

    async def voice_state(self, member, before, after):
        session = self.session
        if session and (not session.connected() or not session.participants()):
            await self.close(expected=session)


def voice_commands(bot, env, home):
    if parse_settings(env) is None:
        if env.get('BARMAN_VOICE_ENABLED', '').lower() == 'true':
            log.warning('barman: voice disabled (incomplete or invalid configuration)')
        return []
    import discord
    from discord import app_commands

    controller = getattr(bot, '_barman_voice_controller', None)
    if controller is None:
        controller = VoiceController(bot, env, home, discord)
        bot._barman_voice_controller = controller
        bot.add_listener(controller.voice_state, 'on_voice_state_update')
        async def disconnected():
            await controller.close()
        bot.add_listener(disconnected, 'on_disconnect')

    group = app_commands.Group(name='голос', description='Бармен: голосовой собеседник', guild_only=True)

    async def join_cmd(interaction):
        await interaction.response.defer(ephemeral=True)
        text = await controller.join(interaction.guild, interaction.user)
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def leave_cmd(interaction):
        await interaction.response.defer(ephemeral=True)
        text = await controller.leave(interaction.guild, interaction.user)
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    group.add_command(app_commands.Command(name='войти', description='Войти в твой голосовой канал', callback=join_cmd))
    group.add_command(app_commands.Command(name='выйти', description='Выйти и забыть голосовую беседу', callback=leave_cmd))
    return [group]
