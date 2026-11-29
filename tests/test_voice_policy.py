import asyncio
from types import SimpleNamespace as NS

from test_voice_runtime import runtime
from barman.voice import parse_settings


def test_managers_override_legacy_speaker_allowlist(tmp_path):
    r = runtime(tmp_path)
    env = dict(r.controller.env, BARMAN_VOICE_MANAGERS='8,9,10')
    assert parse_settings(env).users == frozenset({8,9,10})
    env['BARMAN_VOICE_MANAGERS'] = ''
    assert parse_settings(env) is None


def test_guest_in_joined_channel_can_speak_but_cannot_manage(tmp_path):
    r = runtime(tmp_path)
    guest = NS(id=77, bot=False, guild=r.guild, voice=NS(channel=r.channel))
    r.channel.members.append(guest)
    async def run():
        await r.controller.join(r.guild, guest)
        assert r.controller.session is None
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        await session.respond(77, b'pcm')
        assert len(r.client.sources) == 2
        await r.controller.leave(r.guild, guest)
        assert r.controller.session is session
        r.channel.members = [guest]
        await r.controller.voice_state(r.member, NS(channel=r.channel), NS(channel=None))
        assert r.controller.session is session
        await r.controller.close()
    asyncio.run(run())


def test_unaddressed_speech_never_reaches_tts_or_memory(tmp_path):
    r = runtime(tmp_path)
    contexts = []
    async def skip(text, history, *, voice_context): contexts.append(voice_context); return False
    r.controller.api.addressed = skip
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        before = session.last_activity
        await session.respond(8, b'pcm')
        assert not r.client.sources and r.calls == ['stt']
        assert not session.memory.history((10,20,8))
        assert session.last_activity == before
        assert contexts[0]['other_humans'] == 1
        assert contexts[0]['recent_reply'] is False
        await r.controller.close()
    asyncio.run(run())


def test_recent_conversation_is_private_and_expires(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        session = r.controller.session
        await session.respond(8, b'pcm')
        assert session.attention_context(8)['recent_reply'] is True
        assert session.attention_context(9)['recent_reply'] is False
        session.recent_replies[8] -= 46
        assert session.attention_context(8)['recent_reply'] is False
        await r.controller.close()
    asyncio.run(run())


def test_control_statuses_use_feminine_self_reference(tmp_path):
    r = runtime(tmp_path)
    async def run():
        await r.controller.join(r.guild, r.member)
        assert 'подключена' in await r.controller.join(r.guild, r.member)
        assert 'Вышла' in await r.controller.leave(r.guild, r.member)
    asyncio.run(run())
