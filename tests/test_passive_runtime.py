import asyncio
from datetime import datetime, timezone
import sys
from types import SimpleNamespace as NS

import pytest

from barman.passive_runtime import install_passive


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    class Range:
        def __class_getitem__(cls, item): return int
    class Command:
        def __init__(self, **kwargs): self.__dict__.update(kwargs)
    discord = NS(Member=object, Permissions=lambda **kw: kw,
                 AllowedMentions=NS(none=lambda: 'none'),
                 app_commands=NS(Command=Command, Range=Range))
    monkeypatch.setitem(sys.modules, 'discord', discord)
    guild = NS(id=10)
    bot = NS(user=NS(id=99), listeners={}, tree=NS(add_command=lambda *a, **kw: None),
             get_channel=lambda cid: NS(guild=guild))
    bot.add_listener = lambda fn, event: bot.listeners.update({event: fn})
    bot.remove_listener = lambda fn, event: bot.listeners.pop(event)
    calls, sent = [], []
    async def respond(*args, **kwargs): calls.append(kwargs)
    async def send(text, **kwargs): sent.append((text, kwargs))
    interaction = NS(guild=guild, channel_id=30, user=NS(guild_permissions=NS(manage_roles=True)),
                     response=NS(send_message=send))
    member = NS(id=2, bot=False, guild=guild)
    msg = NS(author=member, channel=NS(id=30), guild=guild, content='Как же вы все без меня справлялись',
             webhook_id=None, mentions=[], reference=None)
    env = {'BARMAN_SCOPE_CHANNEL': '50'}
    commands = install_passive(bot, env, tmp_path, discord, respond)
    return NS(bot=bot, env=env, discord=discord, respond=respond, home=tmp_path,
              command=commands[0], stop=commands[1], interaction=interaction, member=member, msg=msg, calls=calls, sent=sent)


def test_admin_command_enables_listener_and_stop_invalidates_delivery(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        assert len(r.calls) == 1 and r.calls[0]['still_active']()
        await r.stop.callback(r.interaction, r.member)
        assert not r.calls[0]['still_active']()
    asyncio.run(run())
    assert r.command.guild_only and r.command.default_permissions == {'manage_roles': True}
    assert all(kw == {'ephemeral': True, 'allowed_mentions': 'none'} for _, kw in r.sent)


@pytest.mark.parametrize('case', ['nonmoderator', 'dm', 'foreign', 'bot', 'foreign_member', 'missing_scope'])
def test_command_rejects_unauthorized_use(runtime, case):
    r = runtime
    if case == 'nonmoderator': r.interaction.user.guild_permissions.manage_roles = False
    if case == 'dm': r.interaction.guild = None
    if case == 'foreign': r.interaction.guild = NS(id=11)
    if case == 'bot': r.member.bot = True
    if case == 'foreign_member': r.member.guild = NS(id=11)
    if case == 'missing_scope': r.bot.get_channel = lambda cid: None
    asyncio.run(r.command.callback(r.interaction, r.member))
    assert not r.bot._barman_passive[0].sessions
    assert len(r.sent) == 1


@pytest.mark.parametrize('case', ['dm', 'foreign', 'mention', 'reply', 'unresolved_reply', 'webhook'])
def test_listener_never_handles_forbidden_messages(runtime, case):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        if case == 'dm': r.msg.guild = None
        if case == 'foreign': r.msg.guild = NS(id=11)
        if case == 'mention': r.msg.mentions = [r.bot.user]
        if case == 'reply': r.msg.reference = NS(resolved=NS(author=r.bot.user))
        if case == 'unresolved_reply': r.msg.reference = NS(resolved=None)
        if case == 'webhook': r.msg.webhook_id = 9
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert r.calls == []


def test_reinstall_disables_old_pending_delivery(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        install_passive(r.bot, r.env, r.home, r.discord, r.respond)
        assert not r.calls[0]['still_active']()
        assert not r.bot._barman_passive[0].sessions
    asyncio.run(run())


def test_provider_failure_releases_pending_without_logging_body(runtime, caplog):
    r = runtime
    async def fail(*args, **kwargs): raise RuntimeError('private body')
    r.command = install_passive(r.bot, r.env, r.home, r.discord, fail)[0]
    async def run():
        await r.command.callback(r.interaction, r.member)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        assert not r.bot._barman_passive[0].pending
    asyncio.run(run())
    assert 'private body' not in caplog.text


def test_simple_command_names_and_only_member_parameter(runtime):
    import inspect
    r = runtime
    assert r.command.name == 'душни' and r.stop.name == 'недушни'
    assert list(inspect.signature(r.command.callback).parameters) == ['interaction', 'участник']
    assert list(inspect.signature(r.stop.callback).parameters) == ['interaction', 'участник']
    assert r.stop.guild_only and r.stop.default_permissions == {'manage_roles': True}


def test_nonmoderator_cannot_disable_session(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        r.interaction.user.guild_permissions.manage_roles = False
        await r.stop.callback(r.interaction, r.member)
        assert r.bot._barman_passive[0].sessions
    asyncio.run(run())
