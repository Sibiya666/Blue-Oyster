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
            calls.append(dict(kwargs, observed_message_id=args[4].id))
            if kwargs.get('draft_only'):
                return 'Подхвачено: ' + args[4].content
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
    interaction = NS(channel=NS(id=30, send=post, get_partial_message=lambda mid: NS(to_reference=lambda: mid)), followup=NS(send=send), guild=guild, channel_id=30, user=NS(guild_permissions=NS(manage_roles=True)),
                     response=NS(send_message=send))
    member = NS(id=2, bot=False, guild=guild, display_name='Fidel')
    msg = NS(id=100, author=member, channel=NS(id=30), guild=guild, content='Как же вы все без меня справлялись',
             webhook_id=None, mentions=[], reference=None)
    async def history(**kwargs):
        yield NS(id=1 + int((clock.now - initial_time).total_seconds()), author=member,
                 content='Новая реплика выбранного участника')
    initial_time = clock.now
    interaction.channel.history = history
    env = {'BARMAN_SCOPE_CHANNEL': '50'}
    commands = install_passive(bot, env, tmp_path, discord, respond, interval=lambda:180, sleep=pause)
    return NS(bot=bot, env=env, discord=discord, respond=respond, home=tmp_path,
              command=commands[0], stop=commands[1], correction=commands[2], interaction=interaction, member=member, msg=msg, calls=calls, sent=sent, public=public, clock=clock, opening_calls=opening_calls, opening_replies=opening_replies, pause=pause, advance=advance, sleepers=sleepers, post_times=post_times)


def test_admin_command_enables_listener_and_stop_invalidates_delivery(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await asyncio.sleep(0)
        r.clock.now += timedelta(minutes=5)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        assert not r.calls
        r.advance(10)
        await until(lambda: r.calls)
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
        r.advance(10)
        await until(lambda: r.calls)
        install_passive(r.bot, r.env, r.home, r.discord, r.respond, interval=lambda:180, sleep=r.pause)
        assert not r.calls[0]['still_active']()
        assert not r.bot._barman_passive[0].sessions
    asyncio.run(run())


def test_provider_failure_releases_pending_without_logging_body(runtime, caplog):
    r = runtime
    async def fail(*args, **kwargs): raise RuntimeError('private body')
    r.command = install_passive(r.bot, r.env, r.home, r.discord, fail, interval=lambda:180, sleep=r.pause)[0]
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
    assert list(inspect.signature(r.command.callback).parameters) == ['interaction', 'участник', 'напор']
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
        await until(lambda: r.sleepers)
        r.advance(180)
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
        await until(lambda: r.sleepers)
        r.advance(180)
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
        r.command, r.stop, r.correction = install_passive(r.bot, r.env, r.home, r.discord, slow, interval=lambda:180, sleep=r.pause)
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
        r.command, r.stop, r.correction = install_passive(r.bot, r.env, r.home, r.discord, slow, interval=lambda:180, sleep=r.pause)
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
        await until(lambda: r.sleepers)
        r.advance(180)
        await until(lambda: len(r.public) == 2)
        await r.stop.callback(r.interaction, r.member)
        await asyncio.sleep(0)
    asyncio.run(run())
    assert len(r.public) == 2 and r.public[0][0] != r.public[1][0]
    assert 3 <= len(r.opening_calls) <= 4


def test_timer_continues_with_fresh_messages_and_stop_cancels_next_reply(runtime):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        r.advance(179)
        await asyncio.sleep(0)
        assert len(r.public) == 1
        r.advance(1)
        await until(lambda: len(r.public) == 2)
        assert (r.post_times[1] - r.post_times[0]).total_seconds() == 180
        await r.stop.callback(r.interaction, r.member)
        r.advance(120)
        await asyncio.sleep(0)
        assert len(r.public) == 2 and not r.calls
    asyncio.run(run())


def test_default_random_intervals_cover_3_and_7_minutes(runtime, monkeypatch):
    import itertools
    r = runtime
    choices = itertools.cycle((180, 420))
    def random_interval(low, high):
        assert (low, high) == (180, 420)
        return next(choices)
    monkeypatch.setattr('barman.passive_runtime.random.uniform', random_interval)
    r.command, r.stop, r.correction = install_passive(r.bot, r.env, r.home, r.discord, r.respond, sleep=r.pause)
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        r.advance(180)
        await until(lambda: len(r.public) == 2)
        await until(lambda: r.sleepers)
        r.advance(419)
        await asyncio.sleep(0)
        assert len(r.public) == 2
        r.advance(1)
        await until(lambda: len(r.public) == 3)
        assert [(b-a).total_seconds() for a,b in zip(r.post_times,r.post_times[1:])] == [180,420]
        await r.stop.callback(r.interaction, r.member)
    asyncio.run(run())


@pytest.mark.parametrize('reason', ['expiry', 'scope'])
def test_timer_never_posts_after_expiry_or_scope_loss(runtime, reason):
    r = runtime
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        if reason == 'scope': r.bot.get_channel = lambda cid: None
        r.advance(1800 if reason == 'expiry' else 180)
        await until(lambda: not r.bot._barman_passive_tasks)
        assert len(r.public) == 1
    asyncio.run(run())

@pytest.mark.parametrize('latest', ['Че че', 'хуйню не неси, консервная банка'])
def test_timer_uses_latest_eligible_line_instead_of_waiting_draft(runtime, latest):
    r = runtime

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        for mid, line in enumerate(['Первая реплика сюда', latest, '/команда с аргументом'], 100):
            await r.bot.listeners['on_message'](NS(**{**vars(r.msg), 'id': mid, 'content': line}))
        await until(lambda: any((due-r.clock.now).total_seconds() == 10 for due, _ in r.sleepers))
        r.advance(9)
        await asyncio.sleep(0)
        assert not r.calls
        r.advance(1)
        await until(lambda: r.calls)
        assert len(r.public) == 1
        assert len(r.calls) == 1 and r.calls[0]['observed_message_id'] == 101
        await r.stop.callback(r.interaction, r.member)

    asyncio.run(run())


def test_switch_level_discards_prepared_hard_draft(runtime):
    r = runtime

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        assert len(r.opening_calls) == 1
        await r.command.callback(r.interaction, r.member, 1)
        await r.command.callback(r.interaction, r.member)
        assert r.opening_calls[0]['passive'].level == 1
        r.advance(181)
        await until(lambda: len(r.public) == 2)
        assert 'номер 2.' in r.public[-1][0]
        await r.stop.callback(r.interaction, r.member)

    asyncio.run(run())

@pytest.mark.parametrize("author,guild,accepted", [(41, 10, True), (42, 10, False), (41, 11, False)])
def test_only_configured_owner_can_teach_in_scope(runtime, author, guild, accepted):
    r = runtime
    r.env["BARMAN_SEARCH_OWNER"] = "41"
    r.interaction.user.id = author
    r.interaction.guild = NS(id=guild)
    asyncio.run(r.correction.callback(r.interaction, "Оставляй разворот на конец"))
    path = r.home / "skills/yennifer-dushni/SKILL.md"
    assert path.exists() == accepted
    if accepted:
        assert "Оставляй разворот на конец" in path.read_text()
    assert r.sent[-1][1]["ephemeral"]


def test_empty_channel_opens_once_then_skips_idle_ticks(runtime):
    r = runtime
    async def empty(**kwargs):
        for item in ():
            yield item
    r.interaction.channel.history = empty
    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        assert len(r.public) == len(r.opening_calls) == 1
        r.advance(180)
        await until(lambda: any(due > r.clock.now for due, _ in r.sleepers))
        assert len(r.public) == len(r.opening_calls) == 1
        await r.stop.callback(r.interaction, r.member)
    asyncio.run(run())


def test_typing_starts_at_activation_and_ten_seconds_after_target(runtime):
    from contextlib import asynccontextmanager

    r = runtime
    starts = []

    @asynccontextmanager
    async def typing():
        starts.append(r.clock.now)
        yield

    r.msg.channel.typing = r.interaction.channel.typing = typing

    async def run():
        start = r.clock.now
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.public)
        await r.bot.listeners['on_message'](r.msg)
        await asyncio.sleep(0)
        r.advance(9)
        await asyncio.sleep(0)
        assert starts == [start]
        r.advance(1)
        await until(lambda: r.calls)
        assert starts == [start, start + timedelta(seconds=10)]
        await r.bot.listeners['on_message'](r.msg)
        await r.stop.callback(r.interaction, r.member)
        r.advance(10)
        await until(lambda: not r.bot._barman_passive_tasks)
        assert len(starts) == 2

    asyncio.run(run())


def test_one_listener_owns_a_banter_followup(runtime, monkeypatch):
    from barman.chat import install_chat_hooks
    from barman.routed_chat import install_routed_chat

    r = runtime
    chat_checks = []

    async def collect(*args):
        chat_checks.append('context')
        return NS(active=False, snapshots=(), rows=())

    monkeypatch.setattr('barman.common_context.collect_context', collect)
    ctx = NS(register_hook=lambda *args: None)
    env = dict(r.env, DISCORD_ALLOWED_USERS='2')
    context_listener = install_chat_hooks(ctx, env, r.home, lambda: r.bot)
    passive_listener = r.bot.listeners['on_message']
    r.bot.get_channel = lambda cid: NS(id=cid, guild=r.msg.guild)
    install_routed_chat(r.bot, dict(env, BARMAN_CHAT_ROUTES='{"2":"40"}'), r.home)
    routed_listener = r.bot.listeners['on_message']

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.public)
        await asyncio.gather(context_listener(r.msg), routed_listener(r.msg), passive_listener(r.msg))
        await asyncio.sleep(0)
        r.advance(10)
        await until(lambda: r.calls)
        assert len(r.calls) == 1 and not chat_checks
        await r.stop.callback(r.interaction, r.member)
        await context_listener(r.msg)
        await until(lambda: chat_checks)

    asyncio.run(run())


@pytest.mark.parametrize("rubi", [True, False])
def test_rubi_retries_an_unsuitable_improvised_opening_without_context(runtime, rubi):
    r = runtime

    async def no_history(**kwargs):
        for item in ():
            yield item

    r.interaction.channel.history = no_history
    r.opening_replies[:] = [False, "У стойки ставки: чей довод переживёт лёд?"]
    marker = "\n## Рамки Руби в Discord\n" if rubi else ""
    (r.home / "SOUL.md").write_text("Личность Бармена" + marker)

    async def run():
        await r.command.callback(r.interaction, r.member)
        await until(lambda: r.sleepers)
        assert len(r.opening_calls) == (2 if rubi else 1)
        if rubi:
            assert r.public == [("Fidel, У стойки ставки: чей довод переживёт лёд?",
                                 {"allowed_mentions": "none"})]
        else:
            assert not r.public and "не удалось" in r.sent[1][0].casefold()
        await r.stop.callback(r.interaction, r.member)

    asyncio.run(run())
