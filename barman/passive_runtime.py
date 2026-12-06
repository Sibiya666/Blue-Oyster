"""Discord command and listener for temporary banter. Disabled until an admin opts in."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import random
import re

from .passive import PassiveMode, REPLY_COOLDOWN
from .rubi_discord import is_rubi_soul

log = logging.getLogger(__name__)


@asynccontextmanager
async def typing(channel):
    if hasattr(channel, 'typing'):
        async with channel.typing():
            yield
    else:
        yield


async def timer_context(channel, user_id, used_id, *, before=None):
    """Newest eligible remarks in this channel, returned in chronological order."""
    lines = []
    if not hasattr(channel, 'history'):
        return lines
    after = datetime.now(timezone.utc) - timedelta(minutes=15)
    async for msg in channel.history(limit=10, after=after, oldest_first=False):
        if msg.id <= used_id:
            break
        if before is not None and msg.id >= before:
            continue
        if msg.author.id != user_id or msg.author.bot or getattr(msg, 'webhook_id', None):
            continue
        content = (msg.content or '').strip()
        if (not any(c.isalnum() for c in content) or content.startswith(('/', '!'))
                or getattr(msg, 'reference', None) or getattr(msg, 'mentions', ())
                or re.search(r'https?://|<[@#]|@everyone|@here', content, re.I)):
            continue
        lines.append((msg.id, content[:200]))
        if len(lines) == 3:
            break
    return list(reversed(lines))


def passive_session_for(bot, message, now=None):
    """Select the sole responder before ordinary chat starts classifying the message."""
    installed = getattr(bot, '_barman_passive', None)
    if not installed:
        return None
    reference = getattr(message, 'reference', None)
    resolved = getattr(reference, 'resolved', None)
    bot_id = bot.user.id
    mentioned = any(member.id == bot_id for member in getattr(message, 'mentions', ()))
    reply_to_bot = reference is not None and (
        resolved is None or getattr(getattr(resolved, 'author', None), 'id', None) == bot_id)
    return installed[0].eligible_session(message, now or datetime.now(timezone.utc),
                                         addressed=mentioned or reply_to_bot)


def install_passive(bot, env, home, discord, respond, *, interval=None, sleep=None):
    from discord import app_commands

    # A repeated factory call must not leave duplicate listeners or requests alive.
    previous = getattr(bot, '_barman_passive', None)
    if previous:
        old_mode, old_listener = previous
        old_mode.sessions.clear()
        bot.remove_listener(old_listener, 'on_message')
    for old_task in getattr(bot, '_barman_passive_tasks', ()):
        old_task.cancel()
    mode = PassiveMode()
    tasks = set()
    campaigns = {}
    delayed = {}
    skill_revision = 0
    reserved = {}
    generation_lock = asyncio.Lock()
    pause = sleep or asyncio.sleep
    interval = interval or (lambda: random.uniform(180, 420))

    def schedule(token):
        token.next_at = datetime.now(timezone.utc) + timedelta(seconds=max(180, min(420, interval())))

    def in_scope(guild):
        scope_id = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(scope_id)) if scope_id.isdecimal() else None
        return bool(guild and scope and getattr(scope, 'guild', None) and scope.guild.id == guild.id)

    async def configure(interaction, участник, минуты, level=None):
        quiet = discord.AllowedMentions.none()
        async def hidden(text):
            await interaction.response.send_message(text, ephemeral=True, allowed_mentions=quiet)
        if (not in_scope(interaction.guild)
                or not getattr(getattr(interaction.user, 'guild_permissions', None), 'manage_roles', False)):
            await hidden('Нужно право «Управлять ролями» на своём сервере.')
            return
        if (участник.bot or getattr(getattr(участник, 'guild', None), 'id', None) != interaction.guild.id):
            await hidden('Выбери участника этого сервера, не бота.')
            return
        key = (interaction.guild.id, interaction.channel_id, участник.id)
        existing = mode.sessions.get(key)
        if level is not None and level not in (1, 2, 3):
            await hidden("Напор от 1 до 3.")
            return
        if минуты and key in campaigns and existing and datetime.now(timezone.utc) < existing.until:
            existing.until = datetime.now(timezone.utc) + timedelta(minutes=минуты)
            if level is not None:
                existing.level = level
            await hidden(f'Режим уже активен, продлён на {минуты} минут. Напор {existing.level}/3.')
            return
        if минуты and mode.pending:
            await hidden('Уже готовлю колкость. Дождись ответа, затем запусти команду снова.')
            return
        try:
            mode.set(interaction.guild.id, interaction.channel_id, участник.id, минуты, datetime.now(timezone.utc))
        except ValueError as error:
            await hidden(str(error))
            return
        if not минуты:
            retry = delayed.pop(key, None)
            if retry:
                retry.cancel()
            old_task = campaigns.pop(key, None)
            if old_task:
                old_task.cancel()
                if not generation_lock.locked():
                    mode.finish()
        token = (mode.begin_opening(interaction.guild.id, interaction.channel_id, участник.id,
                                    datetime.now(timezone.utc)) if минуты else None)
        if token is not None and level is not None:
            token.level = level
        text = ('Режим для выбранного участника в этом канале выключен.' if минуты == 0 else
                f'Режим включён на {минуты} минут. Напор {level or 3}/3. '
                'Первый панч готовлю сразу, на сообщение реагирую через 10 секунд. Проверяю свежие реплики участника каждые 3–7 минут, без пингов. Отключить: /недушни.')
        try:
            await hidden(text)
        except BaseException:
            if token is not None:
                mode.finish()
            raise
        key = (interaction.guild.id, interaction.channel_id, участник.id)
        def active():
            return (token is not None and mode.sessions.get(key) is token
                    and datetime.now(timezone.utc) < token.until and in_scope(interaction.guild))
        if token is None:
            return
        if not active():
            mode.finish()
            return

        async def opening():
            from types import SimpleNamespace
            from .digest import sanitize
            first = True
            candidate = normalized = None
            try:
                rubi = is_rubi_soul((home / "SOUL.md").read_text(encoding="utf-8"))
            except (OSError, UnicodeError):
                rubi = False

            async def wait_until_due():
                while active() and token.next_at is not None:
                    remaining = (min(token.next_at, token.until) - datetime.now(timezone.utc)).total_seconds()
                    if remaining <= 0:
                        break
                    await pause(remaining)

            try:
                name = discord.utils.escape_markdown(sanitize(getattr(участник, 'display_name', 'Гость'), 80))
                message = SimpleNamespace(guild=interaction.guild, channel=interaction.channel,
                                          author=участник, content='', webhook_id=None)
                while active():
                    delivered = False
                    candidate = normalized = None
                    if not first:
                        await wait_until_due()
                    async with generation_lock:
                        if not active():
                            break
                        mode.pending = True
                        draft_level = token.level
                        draft_revision = skill_revision
                        try:
                            async def generate():
                                nonlocal candidate, normalized
                                message.timer_lines = []
                                if not first and key in delayed:
                                    return
                                retry_empty_opening = False
                                try:
                                    message.timer_lines = await timer_context(
                                        message.channel, участник.id, token.used_id,
                                        before=getattr(interaction, "id", None) if first else None)
                                except discord.HTTPException:
                                    log.info('barman: timer context unavailable')
                                else:
                                    retry_empty_opening = first and rubi and not message.timer_lines
                                if not first and not message.timer_lines:
                                    return
                                async with typing(message.channel):
                                    for attempt in range(2):
                                        history = tuple(mode.openings) + tuple(reserved.values())
                                        text = await respond(bot, env, home, discord, message, passive=token,
                                                             still_active=active, opening_history=history,
                                                             draft_only=True)
                                        if not active():
                                            return
                                        if not isinstance(text, str) or not text.strip():
                                            if retry_empty_opening:
                                                continue
                                            return
                                        body = sanitize(text, 300 - len(name) - 2)
                                        norm = ' '.join(body.casefold().split())
                                        if norm in reserved or any(norm == ' '.join(old.casefold().split()) for old in mode.openings):
                                            continue
                                        candidate, normalized = body, norm
                                        reserved[norm] = body
                                        return
                            await asyncio.wait_for(generate(), timeout=25 if first and rubi else 15)
                        except Exception:
                            log.warning('barman: periodic banter generation failed')
                        finally:
                            mode.finish()
                    if candidate is not None and active():
                        if not active():
                            break
                        from .yennifer_skill import recent, repeated, swear_words
                        published_lines = recent(home)
                        if (draft_level != token.level or draft_revision != skill_revision
                                or (not first and key in delayed)
                                or (message.timer_lines and message.timer_lines[-1][0] <= token.used_id)
                                or repeated(candidate, published_lines)
                                or (draft_level == 3 and swear_words(candidate) & swear_words(" ".join(published_lines[-3:])))):
                            reserved.pop(normalized, None)
                            normalized = None
                            continue
                        try:
                            delivery = interaction.channel.send(f'{name}, {candidate}', allowed_mentions=quiet)
                            await asyncio.wait_for(delivery, timeout=5)
                            if message.timer_lines:
                                token.used_id = max(token.used_id, message.timer_lines[-1][0])
                            mode.openings.append(candidate)
                            delivered = True
                            from .yennifer_skill import published
                            published(home, candidate)
                        except Exception:
                            log.warning('barman: periodic banter delivery failed')
                    if not delivered and first and active():
                        try:
                            await interaction.followup.send('Не удалось подготовить колкость. Попробую снова автоматически.',
                                                            ephemeral=True, allowed_mentions=quiet)
                        except Exception:
                            log.warning('barman: opening failure notification failed')
                    if normalized:
                        reserved.pop(normalized, None)
                    schedule(token)
                    first = False
                    await pause(0)
            finally:
                if normalized:
                    reserved.pop(normalized, None)
                if campaigns.get(key) is asyncio.current_task():
                    campaigns.pop(key, None)

        task = asyncio.create_task(opening())
        campaigns[key] = task
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def enable(interaction, участник, напор=None):
        await configure(interaction, участник, 30, напор)

    async def disable(interaction, участник):
        await configure(interaction, участник, 0)

    commands = []
    for name, callback, description in (
        ('душни', enable, 'Бармен: подкалывать участника в этом канале 30 минут'),
        ('недушни', disable, 'Бармен: прекратить подкалывать участника в этом канале'),
    ):
        callback.__annotations__['участник'] = discord.Member
        if callback is enable:
            callback.__annotations__['напор'] = app_commands.Range[int, 1, 3]
        command = app_commands.Command(name=name, description=description, callback=callback)
        command.default_permissions = discord.Permissions(manage_roles=True)
        command.guild_only = True
        commands.append(command)

    async def correct(interaction, правило: str):
        nonlocal skill_revision
        from .yennifer_skill import add_rule
        owner = env.get("BARMAN_SEARCH_OWNER", "0")
        if not in_scope(interaction.guild) or owner == "0" or str(interaction.user.id) != owner:
            result = "Править навык может только владелец на своём сервере."
        else:
            try:
                add_rule(home, правило)
                skill_revision += 1
                result = "Правка сохранена. Йенифер применит её при следующей генерации."
            except ValueError as error:
                result = str(error)
        await interaction.response.send_message(result, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    correction = app_commands.Command(name="правка-душни", description="Йенифер: сохранить правило подачи", callback=correct)
    correction.guild_only = True
    commands.append(correction)

    async def on_message(message):
        if not in_scope(message.guild):
            return
        now = datetime.now(timezone.utc)
        token = passive_session_for(bot, message, now)
        if token is None:
            return
        key = mode.key(message)
        due = now + timedelta(seconds=10)
        previous = delayed.get(key)
        if previous:
            previous.cancel()
        original = message.content
        initial_level = token.level
        initial_revision = skill_revision

        def active():
            return (initial_revision == skill_revision and in_scope(message.guild)
                    and message.content == original and token.level == initial_level
                    and mode.valid(message, token, datetime.now(timezone.utc)))

        async def run():
            try:
                await pause(max(0, (due - datetime.now(timezone.utc)).total_seconds()))
                async with generation_lock:
                    if not active() or message.id <= token.used_id:
                        return
                    if mode.last:
                        remaining = (mode.last + REPLY_COOLDOWN - datetime.now(timezone.utc)).total_seconds()
                        if remaining > 0:
                            await pause(remaining)
                    if not active():
                        return
                    if mode.begin(message, datetime.now(timezone.utc)) is not token:
                        return
                    try:
                        async with typing(message.channel):
                            posted = await asyncio.wait_for(respond(bot, env, home, discord, message,
                                                                    passive=token, still_active=active), timeout=15)
                        if posted and active():
                            token.used_id = max(token.used_id, message.id)
                            schedule(token)
                    finally:
                        mode.finish()
            except Exception:
                log.warning('barman: passive reply failed')
            finally:
                if delayed.get(key) is asyncio.current_task():
                    delayed.pop(key)

        task = asyncio.create_task(run())
        delayed[key] = task
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    bot.add_listener(on_message, 'on_message')
    bot._barman_passive = (mode, on_message)
    bot._barman_passive_tasks = tasks
    return commands


async def sync_passive_commands(bot, commands, env) -> bool:
    """Publish and bind only our server commands; leave voice and roles untouched."""
    from .reaction_roles import commands_to_push
    names = {'пассив', 'душни', 'недушни', 'правка-душни'}
    fields = {'name', 'description', 'type', 'options', 'default_member_permissions',
              'name_localizations', 'description_localizations', 'nsfw'}
    try:
        await asyncio.wait_for(bot.wait_until_ready(), timeout=30)
        raw = env.get('BARMAN_SCOPE_CHANNEL') or env.get('BARMAN_ROLES_CHANNEL', '')
        scope = bot.get_channel(int(raw)) if raw.isascii() and raw.isdecimal() else None
        guild = getattr(scope, 'guild', None)
        if guild is None:
            log.warning('barman: passive command scope unavailable')
            return False
        for name in names:
            bot.tree.remove_command(name)
        for command in commands:
            bot.tree.add_command(command, guild=guild, override=True)
        existing = await bot.http.get_guild_commands(bot.application_id, guild.id)
        ours = [c for c in existing if c.get('name') in names and c.get('type', 1) == 1]
        desired = [{k: v for k, v in c.to_dict(bot.tree).items() if k in fields} for c in commands]
        wanted = {c['name'] for c in desired}
        for command in ours:
            if command['name'] not in wanted:
                bot.tree.remove_command(command['name'], guild=guild)
                await bot.http.delete_guild_command(bot.application_id, guild.id, command['id'])
        normalized = [{k: v for k, v in c.items() if k in fields} for c in ours if c['name'] in wanted]
        for payload in commands_to_push(desired, normalized):
            await bot.http.upsert_guild_command(bot.application_id, guild.id, payload)
        log.info('barman: passive guild commands synchronized')
        return True
    except Exception:
        log.warning('barman: passive guild command sync failed')
        return False
