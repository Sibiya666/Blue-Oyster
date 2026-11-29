import asyncio
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from barman.voice_runtime import VoiceController, voice_commands


class Client:
    def __init__(self, channel):
        self.channel = channel; self.connected = True; self.sources = []
        self.sink = None; self.playing = False; self.stopped = False
    def is_connected(self): return self.connected
    def is_playing(self): return self.playing
    def listen(self, sink, **kwargs): self.sink = sink
    def stop(self): self.stopped = True
    def stop_listening(self): pass
    async def disconnect(self, **kwargs): self.connected = False
    def play(self, source, *, after):
        self.sources.append(source); after(None)


def runtime(tmp_path, *, api=None):
    env = {'BARMAN_VOICE_ENABLED': 'true', 'BARMAN_VOICE_USERS': '8,9',
           'BARMAN_VOICE_CHANNELS': '20', 'BARMAN_SCOPE_CHANNEL': '50',
           'OPENROUTER_API_KEY': 'private-key'}
    guild = NS(id=10, voice_client=None, me=NS(id=99))
    channel = NS(id=20, guild=guild, members=[])
    channel.permissions_for = lambda member: NS(connect=True, speak=True, view_channel=True)
    client = Client(channel)
    async def connect(**kwargs): guild.voice_client = client; return client
    channel.connect = connect
    member = NS(id=8, bot=False, guild=guild, voice=NS(channel=channel))
    other = NS(id=9, bot=False, guild=guild, voice=NS(channel=channel))
    channel.members = [member, other]
    bot = NS(user=NS(id=99), intents=NS(voice_states=True),
             get_channel=lambda cid: NS(guild=guild), listeners={})
    bot.add_listener = lambda fn, name: bot.listeners.update({name: fn})
    calls = []
    async def transcribe(wav): calls.append('stt'); return 'Привет'
    async def reply(text, history, **kwargs): calls.append(('chat', history)); return 'Здравствуй!'
    async def speak(text): calls.append('tts'); return b'wave'
    async def addressed(*args, **kwargs): return True
    api = api or NS(transcribe=transcribe, addressed=addressed, reply=reply, speak=speak)

    class Sink:
        def __init__(self, write): self.write = write
    receiver = NS(VoiceRecvClient=Client, BasicSink=Sink)
    sources = []
    class Source:
        def __init__(self, data): self.data = data; self.closed = False; sources.append(self)
        def cleanup(self): self.closed = True
    discord = NS(VoiceChannel=type(channel), PCMAudio=lambda stream: Source(stream.read()))
    (tmp_path / 'SOUL.md').write_text('Бармен')
    controller = VoiceController(bot, env, tmp_path, discord, receiver=receiver,
                                 api=api, source_factory=Source)
    return NS(controller=controller, guild=guild, member=member, other=other, channel=channel,
              bot=bot, client=client, calls=calls, sources=sources)


def test_disabled_flag_does_not_import_discord_or_touch_bot(tmp_path):
    class Untouchable:
        def __getattribute__(self, key): pytest.fail('disabled voice touched bot')
    assert voice_commands(Untouchable(), {}, tmp_path) == []


def test_ffmpeg_accepts_only_selected_audio_format_from_pipe(tmp_path, monkeypatch):
    r = runtime(tmp_path)
    calls = []
    r.controller.discord.PCMAudio = lambda data: data.read()
    class Process:
        returncode = 0
        async def communicate(self, data):
            assert data == b'audio'
            return b'\0' * 3840, None
    async def spawn(*args, **kwargs): calls.append(args); return Process()
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    c = VoiceController(r.bot, r.controller.env, tmp_path, r.controller.discord)
    assert asyncio.run(c.source_factory(b'audio')) == b'\0' * 3840
    args = calls[0]
    assert args[args.index('-protocol_whitelist') + 1] == 'pipe,fd'
    assert args[args.index('-f') + 1] == 'wav'
    assert args[args.index('-i') + 1] == 'pipe:0'
    assert args[args.index('-t') + 1] == '60'


def test_decoder_is_reaped_on_cancellation(tmp_path, monkeypatch):
    r = runtime(tmp_path)
    class Process:
        returncode = None
        killed = False
        reaped = False
        async def communicate(self, data): started.set(); await asyncio.Event().wait()
        def kill(self): self.killed = True
        async def wait(self): self.reaped = True; self.returncode = -9
    process = Process()
    async def spawn(*a, **kw): return process
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', spawn)
    c = VoiceController(r.bot, r.controller.env, tmp_path, r.controller.discord)
    async def run():
        nonlocal started
        started = asyncio.Event()
        task = asyncio.create_task(c.source_factory(b'audio'))
        await started.wait(); task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and process.killed and process.reaped
    started = None
    asyncio.run(run())


@pytest.mark.parametrize('kind', ['user', 'bot', 'guild', 'channel', 'not_connected', 'permissions', 'intents'])
def test_join_denied_without_creating_session(tmp_path, kind):
    r = runtime(tmp_path)
    if kind == 'user': r.member.id = 777
    if kind == 'bot': r.member.bot = True
    if kind == 'guild': r.bot.get_channel = lambda cid: NS(guild=NS(id=123))
    if kind == 'channel': r.channel.id = 21
    if kind == 'not_connected': r.member.voice = None
    if kind == 'permissions': r.channel.permissions_for = lambda _: NS(connect=False, speak=False, view_channel=True)
    if kind == 'intents': r.bot.intents.voice_states = False
    async def run():
        await r.controller.join(r.guild, r.member)
        assert r.controller.session is None and r.client.sink is None
    asyncio.run(run())


def test_join_turn_history_and_leave_clear_everything(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        assert session is not None
        await session.respond(8, b'pcm')
        await session.respond(8, b'pcm')
        assert r.calls[0] == 'stt' and len(r.calls[4][1]) == 2
        assert len(r.client.sources) == 4
        await r.controller.leave(r.guild, r.member)
        assert r.controller.session is None and not r.client.connected
        assert not session.memory.history((10, 20, 8))
    asyncio.run(run())


@pytest.mark.parametrize('kind', ['left', 'unauthorized', 'moved', 'disconnected'])
def test_rechecks_before_external_calls(tmp_path, kind):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        if kind == 'left': r.channel.members = [r.other]
        if kind == 'unauthorized': r.member.id = 777
        if kind == 'moved': r.client.channel = NS(id=21)
        if kind == 'disconnected': r.client.connected = False
        await session.respond(8, b'pcm')
        assert not r.calls and not r.client.sources
        await r.controller.close()
    asyncio.run(run())


def test_leave_during_transcription_cancels_and_never_speaks(tmp_path):
    r = runtime(tmp_path)
    async def run():
        started = asyncio.Event()
        async def transcribe(wav): started.set(); await asyncio.Event().wait()
        r.controller.api.transcribe = transcribe
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        # Simulate the session worker processing an utterance.
        session.task.cancel()
        await asyncio.gather(session.task, return_exceptions=True)
        session.task = asyncio.create_task(session.respond(8, b'pcm'))
        await started.wait()
        await r.controller.leave(r.guild, r.member)
        assert session.task.cancelled() and not r.client.sources
    asyncio.run(run())


def test_recheck_after_stt_prevents_tts_for_departed_speaker(tmp_path):
    r = runtime(tmp_path)
    async def transcribe(wav): r.channel.members = [r.other]; return 'Привет'
    r.controller.api.transcribe = transcribe
    async def run():
        await r.controller.join(r.guild, r.member)
        await r.controller.session.respond(8, b'pcm')
        assert not r.calls and not r.client.sources
        await r.controller.close()
    asyncio.run(run())


def test_provider_error_keeps_session_alive_and_no_audio_or_memory(tmp_path):
    r = runtime(tmp_path)
    async def failed(wav): raise RuntimeError('private-key provider body')
    r.controller.api.transcribe = failed
    async def run():
        await r.controller.join(r.guild, r.member)
        await r.controller.session.respond(8, b'pcm')
        assert not r.client.sources and r.controller.session is not None
        assert not r.controller.session.memory.history((10, 20, 8))
        await r.controller.close()
    asyncio.run(run())


def test_no_unauthorized_audio_or_audio_while_busy(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        session.buffer.feed = lambda *a, **kw: pytest.fail('unexpected buffered audio')
        session.receive(NS(id=777, bot=False), NS(pcm=b'pcm'))
        session.receive(None, NS(pcm=b'pcm'))
        session.receive(NS(id=8, bot=True), NS(pcm=b'pcm'))
        session.busy = True
        session.receive(r.member, NS(pcm=b'pcm'))
        await r.controller.close()
    asyncio.run(run())


def test_connection_failure_cleans_up_client(tmp_path):
    r = runtime(tmp_path)
    def fail(*args, **kwargs): raise RuntimeError('decoder unavailable')
    r.client.listen = fail
    async def run():
        await r.controller.join(r.guild, r.member)
        assert not r.client.connected and r.controller.session is None
    asyncio.run(run())


def test_parallel_joins_create_only_one_session(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await asyncio.gather(r.controller.join(r.guild, r.member), r.controller.join(r.guild, r.other))
        assert r.controller.session is not None
        await r.controller.close()
    asyncio.run(run())


def test_voice_state_removes_session_when_last_allowed_member_leaves(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        r.channel.members = []
        await r.controller.voice_state(r.member, NS(channel=r.channel), NS(channel=None))
        assert r.controller.session is None and not r.client.connected
    asyncio.run(run())


def test_join_failure_after_partial_connect_disconnects_client(tmp_path):
    r = runtime(tmp_path)
    async def fail(**kwargs):
        r.guild.voice_client = r.client
        raise RuntimeError('handshake failed')
    r.channel.connect = fail
    async def run():
        await r.controller.join(r.guild, r.member)
        assert not r.client.connected and r.controller.session is None
    asyncio.run(run())


def test_stop_error_still_cancels_worker_and_disconnects(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        def fail(): raise RuntimeError('reader already stopped')
        r.client.stop = fail
        await r.controller.close()
        assert not r.client.connected and session.task.cancelled()
    asyncio.run(run())


def test_session_closes_after_idle_timeout(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        session.last_activity -= 301
        await asyncio.wait_for(session.task, timeout=1)
        assert r.controller.session is None and not r.client.connected
    asyncio.run(run())


def test_departure_during_playback_stops_audio_and_cleans_source(tmp_path):
    r = runtime(tmp_path)
    async def run():
        playing = asyncio.Event()
        def play(source, *, after):
            r.client.sources.append(source); playing.set()
        r.client.play = play
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        session.task.cancel()
        await asyncio.gather(session.task, return_exceptions=True)
        session.task = asyncio.create_task(session.respond(8, b'pcm'))
        await playing.wait()
        r.channel.members = []
        await r.controller.voice_state(r.member, NS(channel=r.channel), NS(channel=None))
        assert session.task.cancelled() and r.sources[0].closed and r.client.stopped
        assert r.controller.session is None
    asyncio.run(run())


def test_leave_during_decode_does_not_cleanup_an_uncreated_source(tmp_path, caplog):
    r = runtime(tmp_path)
    async def run():
        started = asyncio.Event()
        async def decode(audio): started.set(); await asyncio.Event().wait()
        r.controller.source_factory = decode
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        session.task.cancel()
        await asyncio.gather(session.task, return_exceptions=True)
        session.task = asyncio.create_task(session.respond(8, b'pcm'))
        await started.wait()
        await r.controller.close()
        assert session.task.cancelled()
        assert 'source cleanup failed' not in caplog.text
    asyncio.run(run())


def test_acceptance_cue_after_address_check_before_generation(tmp_path):
    r = runtime(tmp_path)
    async def speak(text):
        assert len(r.client.sources) == 1
        cue = r.client.sources[0]
        assert len(cue.data) == 8640 * 4 and cue.closed
        assert any(cue.data)
        return b'answer'
    async def transcribe(wav):
        assert not r.client.sources
        return 'Дракония, привет'
    async def addressed(*args, **kwargs):
        assert not r.client.sources
        return True
    async def reply(*args, **kwargs):
        assert len(r.client.sources) == 1
        return 'Привет!'
    r.controller.api.transcribe = transcribe
    r.controller.api.addressed = addressed
    r.controller.api.reply = reply
    r.controller.api.speak = speak
    async def run():
        await r.controller.join(r.guild, r.member)
        await r.controller.session.respond(8, b'pcm')
        assert len(r.client.sources) == 2
        assert all(source.closed for source in r.sources)
        await r.controller.close()
    asyncio.run(run())


def test_unaddressed_conversation_has_no_cue_or_reply(tmp_path):
    r = runtime(tmp_path)
    async def addressed(*args, **kwargs): return False
    r.controller.api.addressed = addressed
    async def run():
        await r.controller.join(r.guild, r.member)
        await r.controller.session.respond(8, b'pcm')
        assert not r.client.sources
        assert r.calls == ['stt']
        await r.controller.close()
    asyncio.run(run())


def test_cue_failure_does_not_discard_answer(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        async def fail(uid): raise RuntimeError('cue failed')
        r.controller.session.acknowledge = fail
        await r.controller.session.respond(8, b'pcm')
        assert 'tts' in r.calls and len(r.client.sources) == 1
        await r.controller.close()
    asyncio.run(run())


def test_address_check_failure_is_silent(tmp_path):
    r = runtime(tmp_path)
    async def fail(*args, **kwargs): raise RuntimeError('provider failed')
    r.controller.api.addressed = fail
    async def run():
        await r.controller.join(r.guild, r.member)
        await r.controller.session.respond(8, b'pcm')
        assert not r.client.sources and r.calls == ['stt']
        await r.controller.close()
    asyncio.run(run())
