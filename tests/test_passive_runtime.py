import asyncio
from datetime import datetime, timedelta, timezone
import sys
from types import SimpleNamespace as NS

import pytest

from barman.passive_runtime import install_passive


async def until(predicate):
    for _ in range(100):
        if predicate(): return
        await asyncio.sleep(0)
    assert predicate(), 'async callback did not settle'


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    class Range:
        def __class_getitem__(cls, item): return int
    class Command:
        def __init__(self, **kwargs): self.__dict__.update(kwargs)
    discord = NS(Member=object, Permissions=lambda **kw: kw,
                 AllowedMentions=NS(none=lambda: 'none'),
                 utils=NS(escape_markdown=lambda text:text.replace('*', r'\*')),
                 app_commands=NS(Command=Command, Range=Range))
    monkeypatch.setitem(sys.modules, 'discord', discord)
    guild = NS(id=10)
    bot = NS(user=NS(id=99), listeners={}, tree=NS(add_command=lambda *a, **kw: None),
             get_channel=lambda cid: NS(guild=guild))
    bot.add_listener = lambda fn, event: bot.listeners.update({event: fn})
    bot.remove_listener = lambda fn, event: bot.listeners.pop(event)
    calls, sent, public, opening_calls, opening_replies, post_times = [], [], [], [], [], []
    clock = NS(now=datetime.now(timezone.utc))
    sleepers = []
    async def pause(seconds):
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future = asyncio.get_running_loop().create_future()
        sleepers.append((clock.now + timedelta(seconds=seconds), future))
        await future
    def advance(seconds):
        clock.now += timedelta(seconds=seconds)
        for due, future in sleepers:
            if due <= clock.now and not future.done(): future.set_result(None)
    monkeypatch.setattr('barman.passive_runtime.datetime', NS(now=lambda tz:clock.now))
    async def respond(*args, **kwargs):
        if kwargs.get('opening_history') is None:
            calls.append(kwargs)
            return False
        opening_calls.append(kwargs)
        if not kwargs['still_active'](): return False
        text = opening_replies.pop(0) if opening_replies else f'Новая колкость номер {len(opening_calls)}.'
        if kwargs.get('draft_only'):
            return text
        try:
            await args[4].reply(text)
            return True
        except Exception:
            return False
    async def send(text, **kwargs): sent.append((text, kwargs))
    async def post(text, **kwargs): public.append((text, kwargs)); post_times.append(clock.now)
    interaction = NS(channel=NS(id=30, send=post), followup=NS(send=send), guild=guild, channel_id=30, user=NS(guild_permissions=NS(manage_roles=True)),
                     response=NS(send_message=send))
    member = NS(id=2, bot=False, guild=guild, display_name='Fidel')
    msg = NS(author=member, channel=NS(id=30), guild=guild, content='Как же вы все без меня справлялись',
             webhook_id=None, mentions=[], reference=None)
    env = {'BARMAN_SCOPE_CHANNEL': '50'}
    commands = install_passive(bot, env, tmp_path, discord, respond, interval=lambda:60, sleep=pause)
    return NS(bot=bot, env=env, discord=discord, respond=respond, home=tmp_path,
              command=commands[0], stop=commands[1], interaction=interaction, member=member, msg=msg, calls=calls, sent=sent, public=public, clock=clock, opening_calls=opening_calls, opening_replies=opening_replies, pause=pause, advance=advance, sleepers=sleepers, post_times=post_times)


def test_admin_command_enables_listener_and_stop_invalidates_delivery(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        r.clock.now += timedelta(minutes=5)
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
    assert len(r.sent) == 1 and not r.public


@pytest.mark.parametrize('case', ['dm', 'foreign', 'mention', 'reply', 'unresolved_reply', 'webhook'])
def test_listener_never_handles_forbidden_messages(runtime, case):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        r.clock.now += timedelta(minutes=5)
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
        await asyncio.sleep(0)
        r.clock.now += timedelta(minutes=5)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        install_passive(r.bot, r.env, r.home, r.discord, r.respond, interval=lambda:60, sleep=r.pause)
        assert not r.calls[0]['still_active']()
        assert not r.bot._barman_passive[0].sessions
    asyncio.run(run())


def test_provider_failure_releases_pending_without_logging_body(runtime, caplog):
    r = runtime
    async def fail(*args, **kwargs): raise RuntimeError('private body')
    r.command = install_passive(r.bot, r.env, r.home, r.discord, fail, interval=lambda:60, sleep=r.pause)[0]
    async def run():
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        r.clock.now += timedelta(minutes=5)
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
        await asyncio.sleep(0)
        r.interaction.user.guild_permissions.manage_roles = False
        await r.stop.callback(r.interaction, r.member)
        assert r.bot._barman_passive[0].sessions
    asyncio.run(run())


def test_enable_generates_opening_without_waiting_for_target_message(runtime):
    r = runtime
    asyncio.run(r.command.callback(r.interaction, r.member))
    assert len(r.public) == 1 and len(r.opening_calls) == 1 and not r.calls
    assert 'Fidel' in r.public[0][0]
    assert r.public[0][1] == {'allowed_mentions': 'none'}


def test_opening_starts_pause_and_repeated_enable_does_not_spam(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        assert len(r.public) == 1 and not r.calls
    asyncio.run(run())


def test_stop_during_acknowledgement_prevents_opening(runtime):
    r = runtime
    original = r.interaction.response.send_message
    async def send(text, **kwargs):
        await original(text, **kwargs)
        if 'включён' in text:
            await r.stop.callback(r.interaction, r.member)
    r.interaction.response.send_message = send
    asyncio.run(r.command.callback(r.interaction, r.member))
    assert not r.public


def test_display_name_is_sanitized_and_no_mentions_are_allowed(runtime):
    r = runtime
    r.member.display_name = '@everyone **Гость**\n<@123456789>'
    asyncio.run(r.command.callback(r.interaction, r.member))
    text, kwargs = r.public[0]
    assert '@everyone' not in text and '<@' not in text and '\n' not in text
    assert r'\*' in text and kwargs['allowed_mentions'] == 'none'


def test_failed_opening_reports_failure_privately_and_keeps_cooldown(runtime, caplog):
    r = runtime
    async def fail(*a, **kw): raise RuntimeError('private-api-response')
    r.interaction.channel.send = fail
    asyncio.run(r.command.callback(r.interaction, r.member))
    assert len(r.sent) == 2 and 'не удалось' in r.sent[1][0].casefold()
    assert not r.public and 'private-api-response' not in caplog.text


def test_generated_opening_is_fresh_and_duplicate_is_regenerated_once(runtime):
    r = runtime
    r.opening_replies[:] = ['Первая колкость.', 'Первая колкость.', 'Другая колкость.']
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) >= 3 and not r.bot._barman_passive[0].pending)
        r.advance(60)
        await until(lambda: len(r.public) == 2)
        await r.stop.callback(r.interaction, r.member)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert len(r.public) == 2 and r.public[0][0] != r.public[1][0]
    assert 3 <= len(r.opening_calls) <= 4
    assert r.opening_calls[1]['opening_history'] == ('Первая колкость.',)
    assert not r.bot._barman_passive[0].pending


def test_repeated_model_output_is_never_posted_twice(runtime):
    r = runtime
    r.opening_replies[:] = ['Одна колкость.'] * 3
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) == 3 and not r.bot._barman_passive[0].pending)
        assert len(r.public) == 1
        await r.stop.callback(r.interaction, r.member)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert len(r.public) == 1 and len(r.opening_calls) == 3
    assert not r.bot._barman_passive[0].pending


def test_command_acknowledges_before_generation_and_stop_cancels_result(runtime):
    r = runtime
    async def run():
        started, finish = asyncio.Event(), asyncio.Event()
        async def slow(*args, **kwargs):
            started.set()
            await finish.wait()
            return 'Новая колкость.'
        r.command, r.stop = install_passive(r.bot, r.env, r.home, r.discord, slow, interval=lambda:60, sleep=r.pause)
        await asyncio.wait_for(r.command.callback(r.interaction, r.member), timeout=1)
        await started.wait()
        assert r.sent and not r.public
        await r.stop.callback(r.interaction, r.member)
        finish.set()
        await asyncio.sleep(0)
        assert not r.public and not r.bot._barman_passive[0].pending
    asyncio.run(run())


def test_failed_acknowledgement_releases_generation_slot(runtime):
    r = runtime
    async def fail(*a, **kw): raise RuntimeError('ack failed')
    r.interaction.response.send_message = fail
    with pytest.raises(RuntimeError, match='ack failed'):
        asyncio.run(r.command.callback(r.interaction, r.member))
    assert not r.bot._barman_passive[0].pending
    assert not r.opening_calls and not r.public


def test_repeated_command_during_generation_does_not_cancel_first_result(runtime):
    r = runtime
    async def run():
        started, finish = asyncio.Event(), asyncio.Event()
        async def slow(*args, **kwargs):
            started.set()
            await finish.wait()
            return 'Новая колкость.' if kwargs['still_active']() else False
        r.command, r.stop = install_passive(r.bot, r.env, r.home, r.discord, slow, interval=lambda:60, sleep=r.pause)
        await r.command.callback(r.interaction, r.member)
        await started.wait()
        await r.command.callback(r.interaction, r.member)
        assert 'уже активен' in r.sent[-1][0]
        finish.set()
        await asyncio.sleep(0)
        assert len(r.public) == 1
    asyncio.run(run())


def test_deduplication_compares_visible_text_after_length_limit(runtime):
    r = runtime
    r.member.display_name = 'Г' * 70
    r.opening_replies[:] = ['Повтор' * 45 + ' А.', 'Повтор' * 45 + ' Б.', 'Совсем другая колкость.']
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) >= 3 and not r.bot._barman_passive[0].pending)
        r.advance(60)
        await until(lambda: len(r.public) == 2)
        await r.stop.callback(r.interaction, r.member)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert len(r.public) == 2 and r.public[0][0] != r.public[1][0]
    assert 3 <= len(r.opening_calls) <= 4


def test_timer_continues_without_messages_and_stop_cancels_prefetched_reply(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) >= 2 and not r.bot._barman_passive[0].pending)
        r.advance(59)
        await asyncio.sleep(0)
        assert len(r.public) == 1
        r.advance(1)
        await until(lambda: len(r.public) == 2)
        assert (r.post_times[1] - r.post_times[0]).total_seconds() == 60
        await r.stop.callback(r.interaction, r.member)
        r.advance(120)
        await asyncio.sleep(0)
        assert len(r.public) == 2 and not r.calls
    asyncio.run(run())


def test_default_random_intervals_cover_30_and_90_seconds(runtime, monkeypatch):
    import itertools
    r = runtime
    choices = itertools.cycle((30, 90))
    def random_interval(low, high):
        assert (low, high) == (30, 90)
        return next(choices)
    monkeypatch.setattr('barman.passive_runtime.random.uniform', random_interval)
    r.command, r.stop = install_passive(r.bot, r.env, r.home, r.discord, r.respond, sleep=r.pause)
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) >= 2 and not r.bot._barman_passive[0].pending)
        r.advance(30)
        await until(lambda: len(r.public) == 2)
        await until(lambda: len(r.opening_calls) >= 3 and not r.bot._barman_passive[0].pending)
        r.advance(89)
        await asyncio.sleep(0)
        assert len(r.public) == 2
        r.advance(1)
        await until(lambda: len(r.public) == 3)
        assert [(b-a).total_seconds() for a,b in zip(r.post_times,r.post_times[1:])] == [30,90]
        await r.stop.callback(r.interaction, r.member)
    asyncio.run(run())


@pytest.mark.parametrize('reason', ['expiry', 'scope'])
def test_timer_never_posts_after_expiry_or_scope_loss(runtime, reason):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.opening_calls) >= 2 and not r.bot._barman_passive[0].pending)
        if reason == 'scope': r.bot.get_channel = lambda cid: None
        r.advance(1800 if reason == 'expiry' else 60)
        await until(lambda: not r.bot._barman_passive_tasks)
        assert len(r.public) == 1
    asyncio.run(run())


@pytest.mark.parametrize("rubi", [True, False])
def test_rubi_retries_an_unsuitable_improvised_opening(runtime, rubi):
    r = runtime
    r.opening_replies[:] = [False, 'У стойки ставки: чей довод переживёт лёд?']
    if rubi:
        r.member.display_name = 'Гость с грубым ником'
    marker = '\n## Рамки Руби в Discord\n' if rubi else ''
    (r.home / 'SOUL.md').write_text('Личность Бармена' + marker)

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers or not r.bot._barman_passive_tasks)
        initial_calls = [call for call in r.opening_calls if not call['opening_history']]
        assert len(initial_calls) == (2 if rubi else 1)
        if rubi:
            assert r.public == [('У стойки ставки: чей довод переживёт лёд?',
                                 {'allowed_mentions': 'none'})]
        else:
            assert not r.public and 'не удалось' in r.sent[1][0].casefold()
        await r.stop.callback(r.interaction, r.member)

    asyncio.run(run())


def test_rubi_waits_for_a_new_message_after_opening(runtime):
    r = runtime
    (r.home / 'SOUL.md').write_text('Личность Бармена\n## Рамки Руби в Discord\n')

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: len(r.public) == 1)
        r.advance(300)
        await asyncio.sleep(0)
        assert len(r.opening_calls) == 1
        assert len(r.public) == 1
        await r.command.callback(r.interaction, r.member)
        assert 'продлён' in r.sent[-1][0]
        await r.bot.listeners['on_message'](r.msg)
        await until(lambda: r.calls)
        assert r.calls[0]['still_active']()
        await r.stop.callback(r.interaction, r.member)
        assert not r.calls[0]['still_active']()

    asyncio.run(run())


def test_rubi_opening_history_is_scoped_to_the_channel(runtime):
    r = runtime
    (r.home / 'SOUL.md').write_text('Личность Бармена\n## Рамки Руби в Discord\n')

    async def open_and_stop():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: not r.bot._barman_passive_tasks)
        await r.stop.callback(r.interaction, r.member)

    async def run():
        await open_and_stop()
        r.interaction.channel_id = 31
        await open_and_stop()
        r.interaction.channel_id = 30
        await open_and_stop()

    asyncio.run(run())
    assert [call['opening_history'] for call in r.opening_calls] == [
        (), (), ('Новая колкость номер 1.',)
    ]
